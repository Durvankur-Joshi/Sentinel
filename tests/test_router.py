"""Decision router tests (spec 6.6 plus the documented padded/fake assumption)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from sentinel.router import (
    FLAG_DEDUCTION_BP,
    REVIEW_MIN_SCORE_BP,
    STRONG_FINDING_BP,
    VERIFIED_MIN_SCORE_BP,
    RouterDecision,
    route_status,
)

DEFAULT = {"integrity_ok": True, "force_review": False}


def route(
    score_bp: int,
    max_finding_bp: int,
    total_deduction_bp: int,
    *,
    integrity_ok: bool = True,
    force_review: bool = False,
) -> RouterDecision:
    return route_status(
        integrity_ok=integrity_ok,
        score_bp=score_bp,
        max_finding_bp=max_finding_bp,
        total_deduction_bp=total_deduction_bp,
        force_review=force_review,
    )


def test_threshold_constants_match_the_spec() -> None:
    assert VERIFIED_MIN_SCORE_BP == 8000
    assert REVIEW_MIN_SCORE_BP == 5000
    assert STRONG_FINDING_BP == 4000
    assert FLAG_DEDUCTION_BP == 5000


def test_unverifiable_always_wins() -> None:
    for score, max_finding, total in [(10000, 0, 0), (9000, 0, 1000), (0, 4000, 10000)]:
        decision = route(score, max_finding, total, integrity_ok=False)
        assert decision.status == "unverifiable"
        assert decision.reasons == ["an integrity check failed"]
    # Integrity failure wins even when the LLM would force review.
    assert route(10000, 0, 0, integrity_ok=False, force_review=True).status == "unverifiable"


@pytest.mark.parametrize(
    ("score", "max_finding", "total"),
    [
        (10000, 0, 0),
        (8500, 1500, 1500),  # genuine persona: only R8
        (8000, 1500, 2000),  # exactly 8000
        (8000, 3999, 2000),  # highest finding still below 4000
        (9000, 0, 1000),  # LLM-only deduction without a 4000+ finding
    ],
)
def test_verified_cases(score: int, max_finding: int, total: int) -> None:
    decision = route(score, max_finding, total)
    assert decision.status == "verified"
    assert decision.reasons and "8000" in decision.reasons[0]


def test_one_point_below_verified_goes_to_review() -> None:
    decision = route(7999, 1500, 2001)
    assert decision.status == "needs_review"
    assert "review band" in decision.reasons[0]


def test_high_score_with_a_single_4000_finding_is_not_verified() -> None:
    # Independent of whether the score/deduction numbers are self-consistent,
    # the "no single finding of 4000+" guard must block automatic verification.
    decision = route(8000, 4000, 2000)
    assert decision.status == "needs_review"


@pytest.mark.parametrize(
    ("score", "max_finding", "total"),
    [
        (8000, 4000, 2000),
        (7999, 1500, 2001),
        (7500, 0, 2500),
        (6000, 4000, 4000),
        (5000, 0, 5000),
        (5000, 2000, 5000),
        (5000, 4000, 5000),
        (4000, 4000, 6000),  # padded profile: R4 2000 + R6 4000
        (4000, 4000, 6000),  # single 4000 finding, others only 2000
    ],
)
def test_needs_review_cases(score: int, max_finding: int, total: int) -> None:
    assert route(score, max_finding, total).status == "needs_review"


def test_boundary_flags_need_enough_independent_evidence() -> None:
    # score 4999 with only a 2000 bp finding: flagged.
    flagged = route(4999, 2000, 5001)
    assert flagged.status == "flagged"
    assert "flagged" in flagged.reasons[0] or "human" in flagged.reasons[0]

    # Lone severe finding: other findings total 4999 bp (just under 5000) -> review.
    lone = route(1001, 4000, 8999)
    assert lone.status == "needs_review"
    assert "single 4000 bp finding" in lone.reasons[0]

    # Other findings total exactly 5000 bp -> enough to flag automatically.
    backed = route(1000, 4000, 9000)
    assert backed.status == "flagged"

    # 5000 bp lone finding behaves the same way.
    assert route(2500, 5000, 7500).status == "needs_review"
    assert route(0, 5000, 10000).status == "flagged"

    # A scripted fake: 3500 + 2500 + 2000 + 4000 + 2500 = 14500 -> score 0.
    assert route(0, 4000, 10000).status == "flagged"


def test_score_below_5000_with_no_strong_finding_is_flagged() -> None:
    decision = route(4999, 0, 5001)
    assert decision.status == "flagged"
    assert "do not need a human" in decision.reasons[0]


@pytest.mark.parametrize(
    ("score", "max_finding", "total"),
    [(10000, 0, 0), (9000, 0, 1000), (8500, 1500, 1500), (8000, 0, 2000)],
)
def test_force_review_escalates_only(score: int, max_finding: int, total: int) -> None:
    decision = route(score, max_finding, total, force_review=True)
    assert decision.status == "needs_review"
    assert decision.reasons == ["the LLM reviewer forced review (escalate only)"]


def test_force_review_on_an_already_flagged_case_cannot_absolve_it() -> None:
    # Being in the flagged band stays in review; it can never become verified.
    decision = route(4000, 4000, 6000, force_review=True)
    assert decision.status == "needs_review"
    # And a forced case at score 6000 reports the review band reason.
    band = route(6000, 0, 4000, force_review=True)
    assert band.status == "needs_review"
    assert "review band" in band.reasons[0]


def test_all_decision_paths_return_non_empty_reasons() -> None:
    cases = [
        route(10000, 0, 0),
        route(10000, 0, 0, integrity_ok=False),
        route(8500, 1500, 1500),
        route(7000, 0, 3000),
        route(4000, 4000, 6000),
        route(1000, 4000, 9000),
        route(4500, 3500, 5500),
        route(9000, 0, 1000, force_review=True),
    ]
    for decision in cases:
        assert decision.reasons
        assert all(isinstance(reason, str) and reason for reason in decision.reasons)


def test_decision_model_forbids_extra_fields_and_bad_status() -> None:
    with pytest.raises(ValidationError):
        RouterDecision(status="verified", reasons=["ok"], extra="nope")
    with pytest.raises(ValidationError):
        RouterDecision(status="approved", reasons=["not a router status"])
