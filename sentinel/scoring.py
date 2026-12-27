"""Scoring: score_bp = 10000 - min(10000, sum of finding weights) (spec section 6.6).

Rule findings contribute their `weight_bp`. LLM findings contribute by severity
(high 1500, medium 700, low 0) and their total contribution is capped at
3000 bp, so an LLM can escalate a case but never sink it on its own. The LLM
cannot cancel a rule finding either: weights only ever add up.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol

from pydantic import BaseModel, ConfigDict

from sentinel.constants import LLM_TOTAL_CAP_BP, LLM_WEIGHT_BP

LLM_RULE_ID = "LLM"
MAX_SCORE_BP = 10000


class ScorableFinding(Protocol):
    """Anything with a rule id, severity and weight (RuleFinding, ORM Finding)."""

    rule_id: str
    severity: str
    weight_bp: int


class ScoreBreakdown(BaseModel):
    """Every number behind a score, stored with the validation."""

    model_config = ConfigDict(extra="forbid")

    rule_deduction_bp: int
    llm_deduction_bp: int
    total_deduction_bp: int
    score_bp: int
    max_finding_bp: int
    max_rule_finding_bp: int
    llm_capped: bool


def llm_weight_for_severity(severity: str) -> int:
    """LLM finding weight in basis points: high 1500, medium 700, low 0."""
    if severity not in LLM_WEIGHT_BP:
        raise ValueError(f"unknown LLM severity {severity!r}")
    return LLM_WEIGHT_BP[severity]


def score_findings(findings: Iterable[ScorableFinding]) -> ScoreBreakdown:
    """Compute the score from every finding, rule and LLM alike."""
    rule_weights: list[int] = []
    llm_weights: list[int] = []
    for finding in findings:
        if finding.weight_bp < 0:
            raise ValueError("finding weight cannot be negative")
        if finding.rule_id == LLM_RULE_ID:
            llm_weights.append(llm_weight_for_severity(finding.severity))
        else:
            rule_weights.append(finding.weight_bp)

    rule_deduction = sum(rule_weights)
    llm_raw = sum(llm_weights)
    llm_deduction = min(LLM_TOTAL_CAP_BP, llm_raw)
    total_deduction = min(MAX_SCORE_BP, rule_deduction + llm_deduction)
    all_weights = rule_weights + llm_weights
    return ScoreBreakdown(
        rule_deduction_bp=rule_deduction,
        llm_deduction_bp=llm_deduction,
        total_deduction_bp=total_deduction,
        score_bp=MAX_SCORE_BP - total_deduction,
        max_finding_bp=max(all_weights, default=0),
        max_rule_finding_bp=max(rule_weights, default=0),
        llm_capped=llm_raw > LLM_TOTAL_CAP_BP,
    )
