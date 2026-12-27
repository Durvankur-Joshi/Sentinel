"""Rule registry: maps rule ids R1-R8 to their functions (spec section 6.3).

`run_rules` keeps the R1..R8 order so validation output and audit logs are
deterministic. A missing rule id is a programming error and raises KeyError.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from sentinel.rules import (
    r1_timing,
    r2_duration,
    r3_overlap,
    r4_padding,
    r5_duplicates,
    r6_copied,
    r7_bursts,
    r8_claims,
)
from sentinel.rules.base import RuleContext, RuleResult

RuleFunction = Callable[[RuleContext], RuleResult]


@dataclass(frozen=True)
class RuleSpec:
    """One registered rule: id, human title and the function that evaluates it."""

    rule_id: str
    title: str
    evaluate: RuleFunction


RULES: dict[str, RuleSpec] = {
    "R1": RuleSpec("R1", "Scripted timing", r1_timing.evaluate),
    "R2": RuleSpec("R2", "Impossible duration", r2_duration.evaluate),
    "R3": RuleSpec("R3", "Overlapping work", r3_overlap.evaluate),
    "R4": RuleSpec("R4", "Padding", r4_padding.evaluate),
    "R5": RuleSpec("R5", "Duplicate artifacts", r5_duplicates.evaluate),
    "R6": RuleSpec("R6", "Copied work", r6_copied.evaluate),
    "R7": RuleSpec("R7", "Bursts", r7_bursts.evaluate),
    "R8": RuleSpec("R8", "Skill-claim consistency", r8_claims.evaluate),
}

RULE_TITLES: dict[str, str] = {rule_id: spec.title for rule_id, spec in RULES.items()}


def run_rules(
    context: RuleContext, rule_ids: Iterable[str] | None = None
) -> list[RuleResult]:
    """Evaluate the selected rules (all eight by default), in R1..R8 order."""
    selected = list(RULES) if rule_ids is None else list(rule_ids)
    unknown = [rule_id for rule_id in selected if rule_id not in RULES]
    if unknown:
        raise KeyError(f"unknown rule id(s): {', '.join(unknown)}")
    return [RULES[rule_id].evaluate(context) for rule_id in selected]
