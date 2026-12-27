"""R4 Padding: volume made of idle time and easy tasks instead of real work.

Two signals over all consented sessions:
- idle share above 60% of total session time (the worker was mostly away), or
- more than 70% of completed tasks at difficulty 1 (trivial work used to pad).

Difficulty-1 share is measured over completed work events [ASSUMPTION]; session
boundary and idle events carry no real task difficulty.

Weight: 2000 bp if either signal is present. Boundary: exactly 60% / 70% is
allowed ("over" means strictly greater).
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

RULE_ID = "R4"
IDLE_SHARE_BP = 6000  # over 60%
D1_SHARE_BP = 7000  # over 70%
WEIGHT_BP = 2000


def evaluate(context: RuleContext) -> RuleResult:
    sessions = context.session_features()
    total_span = sum(session.span_s for session in sessions)
    total_idle = sum(session.idle_s for session in sessions)
    idle_share = share_bp(total_idle, total_span)

    completed = context.completed_events
    d1_events = [event for event in completed if event.difficulty == 1]
    d1_share = share_bp(len(d1_events), len(completed))

    metrics = {
        "sessions": len(sessions),
        "total_span_s": total_span,
        "total_idle_s": total_idle,
        "idle_share_bp": idle_share,
        "completed_events": len(completed),
        "d1_events": len(d1_events),
        "d1_share_bp": d1_share,
    }

    reasons: list[str] = []
    evidence: list[str] = []
    if idle_share > IDLE_SHARE_BP:
        reasons.append(
            f"idle time is {format_bp(idle_share)} of session time (over 60%)"
        )
        evidence.extend(event.event_id for event in context.events if event.type == "idle")
    if d1_share > D1_SHARE_BP:
        reasons.append(
            f"{format_bp(d1_share)} of completed tasks are difficulty 1 (over 70%)"
        )
        evidence.extend(event.event_id for event in d1_events)
    if not reasons:
        return make_result(RULE_ID, metrics=metrics)

    finding = make_finding(
        RULE_ID,
        WEIGHT_BP,
        "Padding: " + " and ".join(reasons),
        context.order_refs(evidence),
    )
    return make_result(RULE_ID, [finding], metrics)
