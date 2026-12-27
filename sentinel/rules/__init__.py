"""Deterministic rule engine R1-R8 (spec section 6.3).

One rule per file; `registry.py` maps rule ids to functions. Rules only read
the features stored in `events.features` and the event's artifact text; they
never touch the network or an LLM.
"""

from sentinel.rules.base import (
    RuleContext,
    RuleEvent,
    RuleFinding,
    RuleResult,
    Severity,
    make_finding,
    make_result,
    severity_for,
)
from sentinel.rules.registry import RULE_TITLES, RULES, RuleSpec, run_rules

__all__ = [
    "RULES",
    "RULE_TITLES",
    "RuleContext",
    "RuleEvent",
    "RuleFinding",
    "RuleResult",
    "RuleSpec",
    "Severity",
    "make_finding",
    "make_result",
    "run_rules",
    "severity_for",
]
