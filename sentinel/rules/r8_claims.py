"""R8 Skill-claim consistency: a claimed skill needs a few wins, and difficulty
should not leap by 3 or more within a week.

Two signals over completed work events [ASSUMPTION: only completed work events
count as evidence for a claimed skill; tags on boundary or idle events are
ignored]:
- a skill tag on the record with fewer than 3 successful events (the claim is
  barely supported), or
- an event at difficulty d followed, within 7 days (by start time), by an event
  at difficulty d + 3 or higher (a jump no ordinary learning curve shows).

Weight: 1500 bp if either signal is present. Boundary: exactly 3 successes is
enough; a jump of exactly 3 levels within exactly 7 days is flagged.
"""

from __future__ import annotations

from collections import defaultdict

from sentinel.rules.base import RuleContext, RuleEvent, RuleResult, make_finding, make_result

RULE_ID = "R8"
MIN_SUCCESSES = 3
JUMP_DIFFICULTY = 3
JUMP_WINDOW_SECONDS = 7 * 86400
WEIGHT_BP = 1500


def _jump_pairs(completed: list[RuleEvent]) -> list[tuple[RuleEvent, RuleEvent]]:
    ordered = sorted(completed, key=lambda event: (event.started_at, event.seq))
    pairs: list[tuple[RuleEvent, RuleEvent]] = []
    for later_index, later in enumerate(ordered):
        for earlier in ordered[:later_index]:
            gap = (later.started_at - earlier.started_at).total_seconds()
            if gap > JUMP_WINDOW_SECONDS:
                continue
            if later.difficulty - earlier.difficulty >= JUMP_DIFFICULTY:
                pairs.append((earlier, later))
    return pairs


def evaluate(context: RuleContext) -> RuleResult:
    completed = list(context.completed_events)
    claimed: dict[str, list[RuleEvent]] = defaultdict(list)
    successes: dict[str, int] = defaultdict(int)
    for event in completed:
        for tag in event.features.skill_tags:
            claimed[tag].append(event)
            if event.features.success:
                successes[tag] += 1

    weak_skills = sorted(tag for tag in claimed if successes[tag] < MIN_SUCCESSES)
    jump_pairs = _jump_pairs(completed)
    metrics = {
        "skills_claimed": len(claimed),
        "skills_under_supported": len(weak_skills),
        "difficulty_jump_pairs": len(jump_pairs),
    }

    reasons: list[str] = []
    evidence: list[str] = []
    if weak_skills:
        parts = [f"{tag} ({successes[tag]} successful event(s))" for tag in weak_skills]
        reasons.append(
            "skill(s) with fewer than 3 successes: " + ", ".join(parts)
        )
        weak_set = set(weak_skills)
        for event in completed:
            if weak_set & set(event.features.skill_tags):
                evidence.append(event.event_id)
    if jump_pairs:
        biggest = max(later.difficulty - earlier.difficulty for earlier, later in jump_pairs)
        reasons.append(
            f"{len(jump_pairs)} difficulty jump(s) of 3+ levels within 7 days "
            f"(largest jump: {biggest} levels)"
        )
        for earlier, later in jump_pairs:
            evidence.extend((earlier.event_id, later.event_id))
    if not reasons:
        return make_result(RULE_ID, metrics=metrics)

    finding = make_finding(
        RULE_ID,
        WEIGHT_BP,
        "Skill-claim consistency: " + "; ".join(reasons),
        context.order_refs(evidence),
    )
    return make_result(RULE_ID, [finding], metrics)
