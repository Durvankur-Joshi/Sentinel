"""Scoring tests: rule weights, LLM severity weights and caps (spec 6.6)."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from sentinel.constants import LLM_TOTAL_CAP_BP
from sentinel.models import Finding as FindingRow
from sentinel.rules.base import RuleFinding, severity_for
from sentinel.scoring import (
    LLM_RULE_ID,
    MAX_SCORE_BP,
    ScoreBreakdown,
    llm_weight_for_severity,
    score_findings,
)


def rule(rule_id: str, weight_bp: int) -> RuleFinding:
    return RuleFinding(
        rule_id=rule_id,
        severity=severity_for(weight_bp),
        weight_bp=weight_bp,
        explanation="test finding",
        evidence_refs=["e_000001"],
    )


def llm(severity: str, weight_bp: int = 0) -> RuleFinding:
    """An LLM finding; its own weight_bp is ignored in favour of severity."""
    return RuleFinding(
        rule_id=LLM_RULE_ID,
        severity=severity,  # type: ignore[arg-type]
        weight_bp=weight_bp,
        explanation="advice",
        evidence_refs=[],
    )


def test_empty_findings_score_10000() -> None:
    breakdown = score_findings([])
    assert isinstance(breakdown, ScoreBreakdown)
    assert breakdown.model_dump() == {
        "rule_deduction_bp": 0,
        "llm_deduction_bp": 0,
        "total_deduction_bp": 0,
        "score_bp": 10000,
        "max_finding_bp": 0,
        "max_rule_finding_bp": 0,
        "llm_capped": False,
    }


def test_rule_weights_add_up() -> None:
    breakdown = score_findings(
        [rule("R1", 3500), rule("R2", 2500), rule("R4", 2000), rule("R8", 1500)]
    )
    assert breakdown.rule_deduction_bp == 9500
    assert breakdown.llm_deduction_bp == 0
    assert breakdown.total_deduction_bp == 9500
    assert breakdown.score_bp == 500
    assert breakdown.max_finding_bp == 3500
    assert breakdown.max_rule_finding_bp == 3500
    assert breakdown.llm_capped is False


def test_total_deduction_capped_at_10000() -> None:
    breakdown = score_findings([rule("R6", 4000), rule("R5", 4000), rule("R1", 3500)])
    assert breakdown.rule_deduction_bp == 11500
    assert breakdown.total_deduction_bp == MAX_SCORE_BP
    assert breakdown.score_bp == 0
    assert breakdown.max_finding_bp == 4000


@pytest.mark.parametrize(
    ("severity", "expected_deduction"),
    [("high", 1500), ("medium", 700), ("low", 0)],
)
def test_llm_finding_weights_follow_severity(severity: str, expected_deduction: int) -> None:
    # Deliberately weird weight_bp: the LLM's own number must be ignored.
    breakdown = score_findings([llm(severity, weight_bp=9999)])
    assert breakdown.rule_deduction_bp == 0
    assert breakdown.llm_deduction_bp == expected_deduction
    assert breakdown.total_deduction_bp == expected_deduction
    assert breakdown.score_bp == 10000 - expected_deduction
    assert breakdown.llm_capped is False


def test_llm_weight_helper_and_unknown_severity() -> None:
    assert llm_weight_for_severity("high") == 1500
    assert llm_weight_for_severity("medium") == 700
    assert llm_weight_for_severity("low") == 0
    with pytest.raises(ValueError):
        llm_weight_for_severity("critical")
    with pytest.raises(ValueError):
        score_findings([llm("critical")])


def test_llm_total_is_capped_at_3000_without_flagging_until_over() -> None:
    two_high = score_findings([llm("high"), llm("high")])
    assert LLM_TOTAL_CAP_BP == 3000
    assert two_high.llm_deduction_bp == 3000
    assert two_high.llm_capped is False
    assert two_high.score_bp == 7000

    exactly_cap = score_findings([llm("high"), llm("high"), llm("low")])
    assert exactly_cap.llm_deduction_bp == 3000
    assert exactly_cap.llm_capped is False

    over_cap = score_findings([llm("high"), llm("high"), llm("medium")])
    assert over_cap.llm_deduction_bp == 3000
    assert over_cap.llm_capped is True
    assert over_cap.score_bp == 7000

    three_high = score_findings([llm("high"), llm("high"), llm("high")])
    assert three_high.llm_deduction_bp == 3000
    assert three_high.llm_capped is True
    # Raw LLM weight is 1500, not the capped total.
    assert three_high.max_finding_bp == 1500

    many_medium = score_findings([llm("medium") for _ in range(5)])
    assert many_medium.llm_deduction_bp == 3000  # 3500 raw
    assert many_medium.llm_capped is True


def test_llm_and_rules_combine_and_the_10000_cap_applies_last() -> None:
    combined = score_findings([rule("R6", 4000), llm("high")])
    assert combined.rule_deduction_bp == 4000
    assert combined.llm_deduction_bp == 1500
    assert combined.total_deduction_bp == 5500
    assert combined.score_bp == 4500
    assert combined.max_finding_bp == 4000
    assert combined.max_rule_finding_bp == 4000

    saturated = score_findings([rule("R6", 4000), rule("R5", 4000), llm("high"), llm("high")])
    assert saturated.rule_deduction_bp == 8000
    assert saturated.llm_deduction_bp == 3000
    assert saturated.total_deduction_bp == 10000
    assert saturated.score_bp == 0
    assert saturated.llm_capped is False

    over = score_findings(
        [rule("R6", 4000), rule("R5", 4000), llm("high"), llm("high"), llm("high")]
    )
    assert over.llm_capped is True
    assert over.llm_deduction_bp == 3000
    assert over.total_deduction_bp == 10000
    assert over.score_bp == 0


def test_llm_low_never_changes_a_score_even_with_rule_findings() -> None:
    without = score_findings([rule("R4", 2000)])
    with_low = score_findings([rule("R4", 2000), llm("low"), llm("low")])
    assert with_low.score_bp == without.score_bp == 8000


def test_negative_and_invalid_weights_are_rejected() -> None:
    with pytest.raises(ValueError):
        score_findings([rule("R4", 1), rule("R1", -1)])


@dataclass
class StubFinding:
    rule_id: str
    severity: str
    weight_bp: int


def test_score_accepts_orm_like_findings() -> None:
    stubs = [
        StubFinding(rule_id="R4", severity="medium", weight_bp=2000),
        StubFinding(rule_id="R6", severity="high", weight_bp=4000),
        StubFinding(rule_id="LLM", severity="high", weight_bp=0),
    ]
    breakdown = score_findings(stubs)
    assert breakdown.rule_deduction_bp == 6000
    assert breakdown.llm_deduction_bp == 1500
    assert breakdown.score_bp == 2500

    rows = [
        FindingRow(
            validation_id="v_test",
            rule_id="R4",
            severity="medium",
            weight_bp=2000,
            explanation="x",
            evidence_refs=[],
        ),
        FindingRow(
            validation_id="v_test",
            rule_id="LLM",
            severity="medium",
            weight_bp=0,
            explanation="x",
            evidence_refs=[],
        ),
    ]
    row_breakdown = score_findings(rows)
    assert row_breakdown.total_deduction_bp == 2700
    assert row_breakdown.score_bp == 7300
