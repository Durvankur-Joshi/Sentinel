"""R3 Overlapping work: one person cannot work on two tasks at the same time.

If the events of a session overlap for more than 5% of the session's time, the
log claims parallel work that a single worker did not do. Overlap is computed
once per session in `features` (sum of doubly-covered seconds).

Weight: 2000 bp when any session exceeds the 5% threshold. Boundary: exactly 5%
is allowed.
"""

from __future__ import annotations

from sentinel.rules.base import (
    RuleContext,
    RuleResult,
    format_bp,
    make_finding,
    make_result,
)

RULE_ID = "R3"
OVERLAP_THRESHOLD_BP = 500  # 5% of session time
WEIGHT_BP = 2000


def evaluate(context: RuleContext) -> RuleResult:
    offending: list[str] = []
    max_share = 0
    for session_id, events in context.sessions().items():
        share = events[0].features.session.overlap_share_bp
        max_share = max(max_share, share)
        if share > OVERLAP_THRESHOLD_BP:
            offending.append(session_id)
    metrics = {
        "sessions": len(context.sessions()),
        "offending_sessions": len(offending),
        "max_overlap_share_bp": max_share,
        "threshold_bp": OVERLAP_THRESHOLD_BP,
    }
    if not offending:
        return make_result(RULE_ID, metrics=metrics)

    shares = []
    for session_id in offending:
        events = context.sessions()[session_id]
        shares.append(
            f"{session_id} ({format_bp(events[0].features.session.overlap_share_bp)})"
        )
    explanation = (
        f"{len(offending)} session(s) have events overlapping by more than 5% of session "
        f"time: {', '.join(shares)}"
    )
    evidence = [event.event_id for event in context.events if event.session_id in offending]
    finding = make_finding(RULE_ID, WEIGHT_BP, explanation, evidence)
    return make_result(RULE_ID, [finding], metrics)
