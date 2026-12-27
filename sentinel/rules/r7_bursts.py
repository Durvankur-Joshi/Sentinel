"""R7 Bursts: more completed tasks than a person can do in an hour, or a stretch
of activity over 18 hours with no real break.

Criterion A: more than 40 completed work events start within any 60-minute
window (scripted batches finish dozens of tasks per hour).

Criterion B: a continuous stretch of activity longer than 18 hours. A break is
a gap of more than 6 hours between consecutive events [ASSUMPTION: the spec
does not define "break"; 6 hours separates one working day from the next].
Boundaries: exactly 40 events in 60 minutes and exactly 18 hours are allowed.

Weight: 2500 bp if either criterion holds (one finding listing the events).
"""

from __future__ import annotations

from sentinel.rules.base import RuleContext, RuleEvent, RuleResult, make_finding, make_result

RULE_ID = "R7"
MAX_EVENTS_PER_HOUR = 40
WINDOW_SECONDS = 3600
MAX_CONTINUOUS_SECONDS = 18 * 3600
BREAK_GAP_SECONDS = 6 * 3600
WEIGHT_BP = 2500


def _ordered(events: list[RuleEvent] | tuple[RuleEvent, ...]) -> list[RuleEvent]:
    return sorted(events, key=lambda event: (event.started_at, event.seq))


def _densest_window(events: list[RuleEvent]) -> tuple[int, list[RuleEvent]]:
    """Largest number of events whose start times fit in one inclusive 60-minute window."""
    best_count = 0
    best_events: list[RuleEvent] = []
    left = 0
    for right, event in enumerate(events):
        while (
            event.started_at - events[left].started_at
        ).total_seconds() > WINDOW_SECONDS:
            left += 1
        count = right - left + 1
        if count > best_count:
            best_count = count
            best_events = events[left : right + 1]
    return best_count, best_events


def _longest_stretch(events: list[RuleEvent]) -> tuple[int, list[RuleEvent]]:
    """Longest continuous stretch, where a gap over 6 hours starts a new stretch."""
    stretch_start = events[0].started_at
    stretch_end = events[0].ended_at
    stretch_events = [events[0]]
    best_seconds = 0
    best_events: list[RuleEvent] = [events[0]]
    for event in events[1:]:
        if (event.started_at - stretch_end).total_seconds() > BREAK_GAP_SECONDS:
            stretch_start = event.started_at
            stretch_end = event.ended_at
            stretch_events = [event]
        else:
            stretch_events.append(event)
            if event.ended_at > stretch_end:
                stretch_end = event.ended_at
        seconds = int((stretch_end - stretch_start).total_seconds())
        if seconds > best_seconds:
            best_seconds = seconds
            best_events = list(stretch_events)
    return best_seconds, best_events


def evaluate(context: RuleContext) -> RuleResult:
    completed = _ordered(context.completed_events)
    all_events = _ordered(context.events)
    window_count, window_events = _densest_window(completed)
    stretch_seconds, stretch_events = _longest_stretch(all_events)

    metrics = {
        "completed_events": len(completed),
        "max_completed_in_60min": window_count,
        "longest_stretch_s": stretch_seconds,
        "window_s": WINDOW_SECONDS,
        "max_stretch_s": MAX_CONTINUOUS_SECONDS,
    }

    reasons: list[str] = []
    evidence: list[str] = []
    if window_count > MAX_EVENTS_PER_HOUR:
        reasons.append(
            f"{window_count} completed events fall inside one 60-minute window "
            f"(over {MAX_EVENTS_PER_HOUR})"
        )
        evidence.extend(event.event_id for event in window_events)
    if stretch_seconds > MAX_CONTINUOUS_SECONDS:
        hours = stretch_seconds // 3600
        reasons.append(
            f"a continuous stretch of activity lasts about {hours} h with no break over 6 h "
            "(over 18 h)"
        )
        evidence.extend(event.event_id for event in stretch_events)
    if not reasons:
        return make_result(RULE_ID, metrics=metrics)

    finding = make_finding(
        RULE_ID, WEIGHT_BP, "Burst: " + "; ".join(reasons), context.order_refs(evidence)
    )
    return make_result(RULE_ID, [finding], metrics)
