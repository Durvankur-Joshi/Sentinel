"""Evaluation metrics and Wilson 95% confidence intervals (spec 14).

All rates are stored in basis points (integers) so the committed results JSON
stays deterministic and consistent with the rest of the project. Wilson
intervals are computed with the standard normal 95% z-score and rounded to
the nearest basis point.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Label = Literal["genuine", "gaming"]
EvalStatus = Literal["verified", "needs_review", "flagged", "unverifiable"]

GENUINE_PERSONAS: tuple[str, ...] = (
    "genuine",
    "genuine_fast_expert",
    "genuine_night_owl",
)
GAMING_PERSONAS: tuple[str, ...] = (
    "padded",
    "scripted_fake",
    "careful_faker",
)
ALL_PERSONAS: tuple[str, ...] = (
    "genuine",
    "padded",
    "scripted_fake",
    "genuine_fast_expert",
    "genuine_night_owl",
    "careful_faker",
)
EVAL_STATUSES: tuple[EvalStatus, ...] = (
    "verified",
    "needs_review",
    "flagged",
    "unverifiable",
)
WILSON_Z_95 = 1.959963984540054


def label_for(persona: str) -> Label:
    """Ground-truth label of a persona: genuine worker or gaming profile."""
    if persona in GENUINE_PERSONAS:
        return "genuine"
    if persona in GAMING_PERSONAS:
        return "gaming"
    raise ValueError(f"unknown evaluation persona {persona!r}")


def rate_bp(numerator: int, denominator: int) -> int:
    """Integer basis-point rate; 0 when the denominator is empty."""
    if denominator <= 0:
        return 0
    return (numerator * 10000 + denominator // 2) // denominator


def wilson_interval(successes: int, total: int) -> tuple[int, int]:
    """Wilson 95% score interval as (low_bp, high_bp), rounded to integer bp."""
    if total <= 0:
        return 0, 0
    if successes < 0 or successes > total:
        raise ValueError("successes must be between 0 and total")
    p = successes / total
    z2 = WILSON_Z_95 * WILSON_Z_95
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    margin = WILSON_Z_95 * math.sqrt((p * (1.0 - p) + z2 / (4.0 * total)) / total) / denom
    low = max(0.0, center - margin)
    high = min(1.0, center + margin)
    return int(round(low * 10000)), int(round(high * 10000))


class WilsonInterval(BaseModel):
    """A 95% Wilson interval in basis points."""

    model_config = ConfigDict(extra="forbid")

    low_bp: int = Field(ge=0, le=10000)
    high_bp: int = Field(ge=0, le=10000)


class CaseResult(BaseModel):
    """The status one system produced for one persona/seed case."""

    model_config = ConfigDict(extra="forbid")

    persona: str
    seed: int
    label: Label
    status: EvalStatus


class StatusCounts(BaseModel):
    """How many cases ended in each router status."""

    model_config = ConfigDict(extra="forbid")

    verified: int = 0
    needs_review: int = 0
    flagged: int = 0
    unverifiable: int = 0

    def add(self, status: str) -> None:
        if status == "verified":
            self.verified += 1
        elif status == "needs_review":
            self.needs_review += 1
        elif status == "flagged":
            self.flagged += 1
        elif status == "unverifiable":
            self.unverifiable += 1
        else:
            raise ValueError(f"unknown status {status!r}")

    @property
    def total(self) -> int:
        return self.verified + self.needs_review + self.flagged + self.unverifiable


class Metrics(BaseModel):
    """Overall metrics for one system (spec 14 definitions)."""

    model_config = ConfigDict(extra="forbid")

    n: int
    genuine: int
    gaming: int
    correct: int
    validation_accuracy_bp: int
    false_positive_rate_bp: int
    review_rate_bp: int
    gaming_miss_rate_bp: int
    gaming_detection_precision_bp: int
    gaming_detection_recall_bp: int
    precision_ci95: WilsonInterval
    recall_ci95: WilsonInterval
    true_positive: int
    false_positive: int
    false_negative: int
    true_negative: int
    status_counts: StatusCounts


class PersonaMetrics(BaseModel):
    """Per-persona outcome counts, so hard cases are visible individually."""

    model_config = ConfigDict(extra="forbid")

    persona: str
    label: Label
    n: int
    correct: int
    validation_accuracy_bp: int
    review_rate_bp: int
    gaming_miss_rate_bp: int | None
    status_counts: StatusCounts


def _is_correct(case: CaseResult) -> bool:
    if case.label == "genuine":
        return case.status == "verified"
    return case.status in ("flagged", "needs_review")


def _is_gaming_detection(case: CaseResult) -> bool:
    return case.status in ("flagged", "needs_review")


def compute_metrics(cases: Sequence[CaseResult]) -> Metrics:
    """Compute every spec 14 metric for one system over the pooled cases."""
    items = list(cases)
    counts = StatusCounts()
    for case in items:
        counts.add(case.status)
    genuine_cases = [case for case in items if case.label == "genuine"]
    gaming_cases = [case for case in items if case.label == "gaming"]
    n = len(items)
    correct = sum(1 for case in items if _is_correct(case))
    false_positives = sum(
        1 for case in genuine_cases if case.status in ("flagged", "unverifiable")
    )
    reviews = sum(1 for case in items if case.status == "needs_review")
    misses = sum(1 for case in gaming_cases if case.status == "verified")
    # Detection = routed to human review or flagged. Positive class = gaming.
    tp = sum(1 for case in gaming_cases if _is_gaming_detection(case))
    fp = sum(1 for case in genuine_cases if _is_gaming_detection(case))
    fn = sum(1 for case in gaming_cases if not _is_gaming_detection(case))
    tn = sum(1 for case in genuine_cases if not _is_gaming_detection(case))
    precision_low, precision_high = wilson_interval(tp, tp + fp)
    recall_low, recall_high = wilson_interval(tp, tp + fn)
    return Metrics(
        n=n,
        genuine=len(genuine_cases),
        gaming=len(gaming_cases),
        correct=correct,
        validation_accuracy_bp=rate_bp(correct, n),
        false_positive_rate_bp=rate_bp(false_positives, len(genuine_cases)),
        review_rate_bp=rate_bp(reviews, n),
        gaming_miss_rate_bp=rate_bp(misses, len(gaming_cases)),
        gaming_detection_precision_bp=rate_bp(tp, tp + fp),
        gaming_detection_recall_bp=rate_bp(tp, tp + fn),
        precision_ci95=WilsonInterval(low_bp=precision_low, high_bp=precision_high),
        recall_ci95=WilsonInterval(low_bp=recall_low, high_bp=recall_high),
        true_positive=tp,
        false_positive=fp,
        false_negative=fn,
        true_negative=tn,
        status_counts=counts,
    )


def persona_metrics(cases: Sequence[CaseResult]) -> PersonaMetrics:
    """Metrics for one persona (all cases share the same ground-truth label)."""
    items = list(cases)
    if not items:
        raise ValueError("no cases for persona")
    label = items[0].label
    counts = StatusCounts()
    for case in items:
        counts.add(case.status)
    correct = sum(1 for case in items if _is_correct(case))
    reviews = sum(1 for case in items if case.status == "needs_review")
    misses = sum(1 for case in items if case.status == "verified")
    return PersonaMetrics(
        persona=items[0].persona,
        label=label,
        n=len(items),
        correct=correct,
        validation_accuracy_bp=rate_bp(correct, len(items)),
        review_rate_bp=rate_bp(reviews, len(items)),
        gaming_miss_rate_bp=rate_bp(misses, len(items)) if label == "gaming" else None,
        status_counts=counts,
    )


def summarize_cases(
    cases: Sequence[CaseResult],
) -> tuple[Metrics, dict[str, PersonaMetrics]]:
    """Pooled metrics plus per-persona breakdown, preserving persona order."""
    grouped: dict[str, list[CaseResult]] = {}
    for case in cases:
        grouped.setdefault(case.persona, []).append(case)
    by_persona = {
        persona: persona_metrics(items) for persona, items in grouped.items()
    }
    return compute_metrics(cases), by_persona


class VerificationTrials(BaseModel):
    """Timed verification trial summary (spec 14: 5+ people, 3 records each)."""

    model_config = ConfigDict(extra="forbid")

    measured: bool
    target_seconds: int = 60
    participants: int = 0
    records_per_participant: int = 3
    median_seconds: float | None = None
    slowest_seconds: float | None = None
    trials_seconds: list[list[float]] = Field(default_factory=list)
    reason: str | None = None


def summarize_trials(trials_seconds: Sequence[Sequence[float]]) -> VerificationTrials:
    """Summarize raw per-participant verification trials.

    Each inner sequence is one participant's per-record times in seconds. A
    valid measurement needs at least 5 participants with 3 timed records each.
    """
    cleaned = [[float(value) for value in participant] for participant in trials_seconds]
    if not cleaned:
        return VerificationTrials(
            measured=False,
            reason="requires 5+ people who have not seen the project, 3 records each",
        )
    all_times = sorted(value for participant in cleaned for value in participant)
    participants = len(cleaned)
    if participants < 5 or any(len(participant) != 3 for participant in cleaned):
        # Keep partial data visible rather than pretending it is a valid trial.
        median = _median(all_times)
        return VerificationTrials(
            measured=False,
            participants=participants,
            median_seconds=median,
            slowest_seconds=max(all_times),
            trials_seconds=cleaned,
            reason="protocol needs at least 5 participants with exactly 3 records each",
        )
    median = _median(all_times)
    return VerificationTrials(
        measured=True,
        participants=participants,
        median_seconds=median,
        slowest_seconds=max(all_times),
        trials_seconds=cleaned,
    )


def _median(values: Sequence[float]) -> float:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return float(ordered[middle])
    return (ordered[middle - 1] + ordered[middle]) / 2.0


__all__ = [
    "ALL_PERSONAS",
    "EVAL_STATUSES",
    "GAMING_PERSONAS",
    "GENUINE_PERSONAS",
    "CaseResult",
    "EvalStatus",
    "Label",
    "Metrics",
    "PersonaMetrics",
    "StatusCounts",
    "VerificationTrials",
    "WilsonInterval",
    "compute_metrics",
    "label_for",
    "persona_metrics",
    "rate_bp",
    "summarize_cases",
    "summarize_trials",
    "wilson_interval",
]
