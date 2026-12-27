"""Shared types for the rule engine: rule context, findings and per-rule results.

A rule receives a `RuleContext` (the consented events with their stored
features) and returns a `RuleResult`: zero or more findings plus the integer
numbers behind the rule so the review console can show its work.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from sentinel.features import EventFeatures, parse_ts

Severity = Literal["low", "medium", "high"]


def severity_for(weight_bp: int) -> Severity:
    """Map a basis-point weight to a plain severity label."""
    if weight_bp >= 4000:
        return "high"
    if weight_bp >= 2000:
        return "medium"
    return "low"


def format_bp(value_bp: int) -> str:
    """Render basis points as a percentage string with two decimals (no float maths)."""
    return f"{value_bp // 100}.{value_bp % 100:02d}%"


class RuleFinding(BaseModel):
    """One rule or LLM finding attached to a validation (spec 6.3)."""

    model_config = ConfigDict(extra="forbid")

    rule_id: str
    severity: Severity
    weight_bp: int = Field(ge=0, le=10000)
    explanation: str
    evidence_refs: list[str]


class RuleResult(BaseModel):
    """What one rule decided, plus the numbers behind it."""

    model_config = ConfigDict(extra="forbid")

    rule_id: str
    findings: list[RuleFinding] = Field(default_factory=list)
    metrics: dict[str, int] = Field(default_factory=dict)

    @property
    def triggered(self) -> bool:
        return bool(self.findings)


@dataclass(frozen=True)
class RuleEvent:
    """A consented event reduced to what rules need (features + artifact)."""

    event_id: str
    session_id: str
    seq: int
    type: str
    started_at: datetime
    ended_at: datetime
    artifact_sha: str | None
    artifact_text: str | None
    features: EventFeatures

    @property
    def completed(self) -> bool:
        return self.features.completed

    @property
    def duration_s(self) -> int:
        return self.features.duration_s

    @property
    def difficulty(self) -> int:
        return self.features.difficulty


@dataclass(frozen=True)
class RuleContext:
    """The consented events of one validation, in log order."""

    events: tuple[RuleEvent, ...]

    def __post_init__(self) -> None:
        if not self.events:
            raise ValueError("a rule context needs at least one event")

    @property
    def completed_events(self) -> tuple[RuleEvent, ...]:
        """Completed work events: task_completed, workflow_built, problem_solved."""
        return tuple(event for event in self.events if event.completed)

    @property
    def artifact_events(self) -> tuple[RuleEvent, ...]:
        return tuple(event for event in self.events if event.artifact_text is not None)

    def sessions(self) -> OrderedDict[str, tuple[RuleEvent, ...]]:
        """Events grouped by session, sessions ordered by their start time."""
        grouped: dict[str, list[RuleEvent]] = {}
        for event in self.events:
            grouped.setdefault(event.session_id, []).append(event)
        ordered = sorted(
            grouped.items(),
            key=lambda item: (item[1][0].features.session.start, item[0]),
        )
        return OrderedDict((session_id, tuple(items)) for session_id, items in ordered)

    def session_features(self) -> list[Any]:
        """One `SessionFeatures` object per session, ordered by session start."""
        return [events[0].features.session for events in self.sessions().values()]

    def order_refs(self, refs: Iterable[str]) -> list[str]:
        """Return event ids in log order without duplicates."""
        wanted = set(refs)
        return [event.event_id for event in self.events if event.event_id in wanted]

    @classmethod
    def from_rows(cls, rows: Sequence[Any]) -> RuleContext:
        """Build a context from ORM `Event` rows (or any object with the same attributes).

        Rows must already carry features (`ensure_event_features` fills missing ones).
        """
        events: list[RuleEvent] = []
        for row in rows:
            if row.features is None:
                raise ValueError(f"event {row.id} has no stored features")
            features = EventFeatures.model_validate(row.features)
            events.append(
                RuleEvent(
                    event_id=row.id,
                    session_id=row.session_id,
                    seq=row.seq,
                    type=row.type,
                    started_at=parse_ts(row.started_at),
                    ended_at=parse_ts(row.ended_at),
                    artifact_sha=row.artifact_sha,
                    artifact_text=row.artifact_text,
                    features=features,
                )
            )
        if not events:
            raise ValueError("no events to evaluate")
        return cls(events=tuple(events))


def make_finding(
    rule_id: str,
    weight_bp: int,
    explanation: str,
    evidence_refs: Iterable[str],
) -> RuleFinding:
    """Build a finding; severity is derived from the weight so it stays consistent."""
    return RuleFinding(
        rule_id=rule_id,
        severity=severity_for(weight_bp),
        weight_bp=weight_bp,
        explanation=explanation,
        evidence_refs=list(evidence_refs),
    )


def make_result(
    rule_id: str,
    findings: Iterable[RuleFinding] = (),
    metrics: dict[str, int] | None = None,
) -> RuleResult:
    return RuleResult(rule_id=rule_id, findings=list(findings), metrics=metrics or {})
