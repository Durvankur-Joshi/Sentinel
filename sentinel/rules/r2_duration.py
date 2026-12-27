"""R2 Impossible duration: a task finished faster than a person plausibly could.

Minimum durations by difficulty (30 s, 90 s, 240 s, 600 s, 1200 s) are the
lower bound in spec 6.3. A completed work event below its minimum is evidence
of a script replaying steps, not someone working.

Weights [TUNE]: 2500 bp when more than 20% of completed events are too short,
otherwise 1000 bp. Boundary: the minimum itself is allowed; exactly 20% is low.
"""

from __future__ import annotations

from sentinel.constants import DIFFICULTY_MIN_SECONDS
from sentinel.features import share_bp
from sentinel.rules.base import (
    RuleContext,
    RuleResult,
    format_bp,
    make_finding,
    make_result,
)

RULE_ID = "R2"
HIGH_SHARE_BP = 2000  # over 20%
HIGH_WEIGHT_BP = 2500
LOW_WEIGHT_BP = 1000


def evaluate(context: RuleContext) -> RuleResult:
    completed = context.completed_events
    flagged = [
        event
        for event in completed
        if event.duration_s < DIFFICULTY_MIN_SECONDS[event.difficulty]
    ]
    share = share_bp(len(flagged), len(completed))
    metrics = {
        "completed_events": len(completed),
        "flagged_events": len(flagged),
        "flagged_share_bp": share,
    }
    if not flagged:
        return make_result(RULE_ID, metrics=metrics)

    weight = HIGH_WEIGHT_BP if share > HIGH_SHARE_BP else LOW_WEIGHT_BP
    explanation = (
        f"{len(flagged)} of {len(completed)} completed events finished below the minimum "
        f"duration for their difficulty ({format_bp(share)}; above 20% raises the weight)"
        if share > HIGH_SHARE_BP
        else f"{len(flagged)} of {len(completed)} completed events finished below the minimum "
        f"duration for their difficulty ({format_bp(share)})"
    )
    finding = make_finding(RULE_ID, weight, explanation, [e.event_id for e in flagged])
    return make_result(RULE_ID, [finding], metrics)
