"""R5 Duplicate artifacts: the same artifact submitted more than once.

An identical SHA-256 in two or more events means the worker (or a script)
reused one piece of work to claim several completed tasks. Exact equality is
checked by the artifact hash, not by fuzzy text similarity (that is R6).

Weight: 4000 bp, one finding listing every event that shares a hash.
"""

from __future__ import annotations

from collections import defaultdict

from sentinel.rules.base import RuleContext, RuleResult, make_finding, make_result

RULE_ID = "R5"
WEIGHT_BP = 4000


def evaluate(context: RuleContext) -> RuleResult:
    groups: dict[str, list[str]] = defaultdict(list)
    artifact_events = 0
    for event in context.artifact_events:
        if event.artifact_sha is None:
            continue
        artifact_events += 1
        groups[event.artifact_sha].append(event.event_id)

    duplicates = {sha: ids for sha, ids in groups.items() if len(ids) > 1}
    metrics = {
        "artifact_events": artifact_events,
        "duplicate_groups": len(duplicates),
        "duplicate_events": sum(len(ids) for ids in duplicates.values()),
        "max_copies": max((len(ids) for ids in duplicates.values()), default=0),
    }
    if not duplicates:
        return make_result(RULE_ID, metrics=metrics)

    parts = [
        f"sha256 {sha[:12]}... appears in {len(ids)} events" for sha, ids in duplicates.items()
    ]
    explanation = (
        f"{len(duplicates)} artifact hash(es) are reused across "
        f"{metrics['duplicate_events']} events: " + "; ".join(parts)
    )
    evidence = context.order_refs(
        event_id for ids in duplicates.values() for event_id in ids
    )
    finding = make_finding(RULE_ID, WEIGHT_BP, explanation, evidence)
    return make_result(RULE_ID, [finding], metrics)
