"""Decision router: maps integrity, score and findings to a status (spec 6.6).

Statuses: `unverifiable`, `verified`, `needs_review`, `flagged`.
The score and status are always recomputed here from findings; nothing an
agent or LLM says about the status is trusted.

[ASSUMPTION] The spec's router table and its demo script disagree for a padded
profile. R4 (2000 bp) plus R6 strong (4000 bp) is a 6000 bp deduction, so the
table's "score < 5000 -> flagged" row would flag it, yet the demo says padded
profiles reach human review while scripted fakes are flagged. Resolution used
here: "any single finding of 4000+" forces `needs_review` unless the *other*
findings alone already cross the flagged threshold (5000 bp of deduction
without the largest finding). A padded profile (R4 2000 + R6 4000) therefore
goes to review; a scripted fake with several independent findings (R1, R2, R4,
R6, R7) is flagged. Tuned on the dev set only; D6 revisits it.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

RouterStatus = Literal["verified", "needs_review", "flagged", "unverifiable"]

VERIFIED_MIN_SCORE_BP = 8000
REVIEW_MIN_SCORE_BP = 5000
FLAG_DEDUCTION_BP = 10000 - REVIEW_MIN_SCORE_BP
STRONG_FINDING_BP = 4000


class RouterDecision(BaseModel):
    """Status chosen by code, with plain-word reasons for the audit log."""

    model_config = ConfigDict(extra="forbid")

    status: RouterStatus
    reasons: list[str]


def route_status(
    *,
    integrity_ok: bool,
    score_bp: int,
    max_finding_bp: int,
    total_deduction_bp: int,
    force_review: bool = False,
) -> RouterDecision:
    """Route one case. `force_review` is the LLM Reviewer's escalate-only flag."""
    if not integrity_ok:
        return RouterDecision(
            status="unverifiable", reasons=["an integrity check failed"]
        )

    if score_bp >= VERIFIED_MIN_SCORE_BP and max_finding_bp < STRONG_FINDING_BP:
        if not force_review:
            return RouterDecision(
                status="verified",
                reasons=[
                    f"score {score_bp} >= {VERIFIED_MIN_SCORE_BP} and no finding of "
                    f"{STRONG_FINDING_BP}+ bp"
                ],
            )
        return RouterDecision(
            status="needs_review",
            reasons=["the LLM reviewer forced review (escalate only)"],
        )

    if score_bp >= REVIEW_MIN_SCORE_BP:
        return RouterDecision(
            status="needs_review",
            reasons=[f"score {score_bp} is in the review band {REVIEW_MIN_SCORE_BP}-7999"],
        )

    if force_review:
        return RouterDecision(
            status="needs_review",
            reasons=["the LLM reviewer forced review (escalate only)"],
        )

    if (
        max_finding_bp >= STRONG_FINDING_BP
        and total_deduction_bp - max_finding_bp < FLAG_DEDUCTION_BP
    ):
        return RouterDecision(
            status="needs_review",
            reasons=[
                f"score {score_bp} < {REVIEW_MIN_SCORE_BP} but a single "
                f"{max_finding_bp} bp finding is not backed by enough other evidence to "
                "flag automatically"
            ],
        )

    return RouterDecision(
        status="flagged",
        reasons=[
            f"score {score_bp} < {REVIEW_MIN_SCORE_BP} with findings that do not need a "
            "human to confirm"
        ],
    )
