"""R1 Scripted timing: machine-regular action gaps betray a scripted worker.

A person's pauses vary a lot (gap CV 0.5 to 1.2 in genuine logs); a script that
fires actions on a timer has gap_cv_milli well under 150. Only events with at
least 20 actions are eligible, because short bursts of typing are noisy.

Weights [TUNE]: 3500 bp when more than 30% of eligible events look scripted,
otherwise 1500 bp. Boundary: exactly 150 is not flagged; exactly 30% is low.
"""

from __future__ import annotations

from sentinel.features import share_bp
from sentinel.rules.base import (
    RuleContext,
    RuleResult,
    format_bp,
    make_finding,
    make_result,
)

RULE_ID = "R1"
MIN_ACTIONS = 20
CV_THRESHOLD_MILLI = 150
HIGH_SHARE_BP = 3000  # over 30%
HIGH_WEIGHT_BP = 3500
LOW_WEIGHT_BP = 1500


def evaluate(context: RuleContext) -> RuleResult:
    eligible = [
        event
        for event in context.events
        if event.features.actions is not None
        and event.features.gap_cv_milli is not None
        and event.features.actions >= MIN_ACTIONS
    ]
    flagged = [
        event
        for event in eligible
        if event.features.gap_cv_milli is not None
        and event.features.gap_cv_milli < CV_THRESHOLD_MILLI
    ]
    share = share_bp(len(flagged), len(eligible))
    metrics = {
        "eligible_events": len(eligible),
        "flagged_events": len(flagged),
        "flagged_share_bp": share,
        "threshold_cv_milli": CV_THRESHOLD_MILLI,
    }
    if not flagged:
        return make_result(RULE_ID, metrics=metrics)

    weight = HIGH_WEIGHT_BP if share > HIGH_SHARE_BP else LOW_WEIGHT_BP
    explanation = (
        f"{len(flagged)} of {len(eligible)} events with at least {MIN_ACTIONS} actions have "
        f"gap_cv_milli below {CV_THRESHOLD_MILLI} ({format_bp(share)} of eligible events; "
        "above 30% raises the weight)"
        if share > HIGH_SHARE_BP
        else f"{len(flagged)} of {len(eligible)} events with at least {MIN_ACTIONS} actions "
        f"have gap_cv_milli below {CV_THRESHOLD_MILLI} ({format_bp(share)} of eligible events)"
    )
    finding = make_finding(
        RULE_ID, weight, explanation, [event.event_id for event in flagged]
    )
    return make_result(RULE_ID, [finding], metrics)
