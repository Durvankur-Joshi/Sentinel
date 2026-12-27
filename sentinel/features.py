"""Feature extraction: computed once per session and stored in `events.features` (spec 6.3).

Every rule reads these features instead of recomputing durations, idle share,
overlap or shares. Each event's `features` JSON carries its own numbers plus a
copy of its session's aggregate numbers, so a rule run needs nothing but the
stored event rows.

All numbers are integers: seconds, basis points (10000 = 100%) and counts.
[ASSUMPTION] "Difficulty-1 share" and "success rate" are measured over
completed work events (task_completed, workflow_built, problem_solved), because
session boundary and idle events carry no real task difficulty.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Text, cast, or_, select
from sqlalchemy.orm import Session

from sentinel.models import Event
from sentinel.models import LogBatch as LogBatchRow
from sentinel.schemas import LogBatch, LogEvent

COMPLETED_TYPES: frozenset[str] = frozenset({"task_completed", "workflow_built", "problem_solved"})
TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def parse_ts(text: str) -> datetime:
    """Parse the shared `YYYY-MM-DDTHH:MM:SSZ` UTC timestamp format."""
    return datetime.strptime(text, TIMESTAMP_FORMAT).replace(tzinfo=UTC)


def format_ts(moment: datetime) -> str:
    """Format a timezone-aware datetime as `YYYY-MM-DDTHH:MM:SSZ`."""
    if moment.tzinfo is None:
        raise ValueError("datetime must be timezone-aware")
    return moment.astimezone(UTC).strftime(TIMESTAMP_FORMAT)


def share_bp(part: int, whole: int) -> int:
    """Integer basis-point share (0 when the denominator is zero)."""
    if whole <= 0:
        return 0
    return (part * 10000) // whole


class SessionFeatures(BaseModel):
    """Aggregate numbers for one session, embedded in each of its events."""

    model_config = ConfigDict(extra="forbid")

    session_id: str
    start: str
    end: str
    span_s: int
    events: int
    completed: int
    success: int
    success_bp: int
    idle_s: int
    idle_share_bp: int
    overlap_s: int
    overlap_share_bp: int
    d1: int
    d1_share_bp: int
    work_s: int
    max_difficulty: int
    artifacts: int
    skills: list[str]


class EventFeatures(BaseModel):
    """Per-event features stored in `events.features`."""

    model_config = ConfigDict(extra="forbid")

    duration_s: int
    difficulty: int
    skill_tags: list[str]
    completed: bool
    success: bool | None
    actions: int | None
    gap_cv_milli: int | None
    gap_mean_ms: int | None
    artifact_chars: int
    session: SessionFeatures


class SessionSummary(BaseModel):
    """A session as shown in `GET /api/users/{id}/sessions`."""

    model_config = ConfigDict(extra="forbid")

    session_id: str
    batch_id: str
    start: str
    end: str
    span_s: int
    events: int
    completed: int
    success: int
    success_bp: int
    idle_s: int
    idle_share_bp: int
    overlap_s: int
    overlap_share_bp: int
    d1: int
    d1_share_bp: int
    work_s: int
    max_difficulty: int
    artifacts: int
    skills: list[str]


def _duration_s(event: LogEvent) -> int:
    seconds = int((parse_ts(event.ended_at) - parse_ts(event.started_at)).total_seconds())
    return max(0, seconds)


def _overlap_seconds(intervals: list[tuple[datetime, datetime]]) -> int:
    """Seconds covered by two or more intervals at once (zero-length events ignored).

    Sweep line over start (+1) and end (-1) points; ends sort before starts at
    the same instant so back-to-back events do not count as overlapping. Triple
    overlap is counted once (unlike summing pairwise overlaps).
    """
    points: list[tuple[datetime, int]] = []
    for start, end in intervals:
        if end > start:
            points.append((start, 1))
            points.append((end, -1))
    points.sort(key=lambda item: (item[0], item[1]))
    overlap = 0
    active = 0
    previous: datetime | None = None
    for moment, delta in points:
        if previous is not None and active >= 2:
            overlap += int((moment - previous).total_seconds())
        active += delta
        previous = moment
    return overlap


def _session_features(session_id: str, events: list[LogEvent]) -> SessionFeatures:
    starts = [parse_ts(event.started_at) for event in events]
    ends = [parse_ts(event.ended_at) for event in events]
    boundary_starts = [
        parse_ts(event.started_at) for event in events if event.type == "session_start"
    ]
    boundary_ends = [parse_ts(event.ended_at) for event in events if event.type == "session_end"]
    start = min(boundary_starts) if boundary_starts else min(starts)
    end = max(boundary_ends) if boundary_ends else max(ends)
    span_s = max(0, int((end - start).total_seconds()))

    idle_s = sum(_duration_s(event) for event in events if event.type == "idle")
    overlap_s = _overlap_seconds(list(zip(starts, ends, strict=True)))
    completed = [event for event in events if event.type in COMPLETED_TYPES]
    success = sum(
        1 for event in completed if event.outcome is not None and event.outcome.success
    )
    d1 = sum(1 for event in completed if event.difficulty == 1)
    work_s = sum(_duration_s(event) for event in completed)
    skills = sorted({tag for event in events for tag in event.skill_tags})
    return SessionFeatures(
        session_id=session_id,
        start=format_ts(start),
        end=format_ts(end),
        span_s=span_s,
        events=len(events),
        completed=len(completed),
        success=success,
        success_bp=share_bp(success, len(completed)),
        idle_s=idle_s,
        idle_share_bp=share_bp(idle_s, span_s),
        overlap_s=overlap_s,
        overlap_share_bp=share_bp(overlap_s, span_s),
        d1=d1,
        d1_share_bp=share_bp(d1, len(completed)),
        work_s=work_s,
        max_difficulty=max((event.difficulty for event in completed), default=0),
        artifacts=sum(1 for event in events if event.artifact is not None),
        skills=skills,
    )


def _event_features(event: LogEvent, session: SessionFeatures) -> EventFeatures:
    interaction = event.interaction
    return EventFeatures(
        duration_s=_duration_s(event),
        difficulty=event.difficulty,
        skill_tags=list(event.skill_tags),
        completed=event.type in COMPLETED_TYPES,
        success=event.outcome.success if event.outcome is not None else None,
        actions=interaction.actions if interaction is not None else None,
        gap_cv_milli=interaction.gap_cv_milli if interaction is not None else None,
        gap_mean_ms=interaction.gap_mean_ms if interaction is not None else None,
        artifact_chars=len(event.artifact.text) if event.artifact is not None else 0,
        session=session,
    )


def compute_batch_features(batch: LogBatch) -> dict[str, EventFeatures]:
    """Compute features for every event of a validated batch, keyed by event_id."""
    grouped: dict[str, list[LogEvent]] = defaultdict(list)
    for event in batch.events:
        grouped[event.session_id].append(event)

    features: dict[str, EventFeatures] = {}
    for session_id, events in grouped.items():
        session = _session_features(session_id, events)
        for event in events:
            features[event.event_id] = _event_features(event, session)
    return features


def ensure_event_features(session: Session, batch_ids: Iterable[str]) -> int:
    """Fill `events.features` for any event of `batch_ids` whose features are missing.

    Ingest already stores features when a batch is verified; this repairs rows
    written before features existed (for example a database created in D1).
    Returns the number of recomputed batches.
    """
    wanted = sorted(set(batch_ids))
    if not wanted:
        return 0
    # One query finds every batch that needs repair, so the normal (already
    # populated) case costs nothing even with many batches per user. The JSON
    # column keeps a missing value as SQL NULL *or* the JSON literal 'null'
    # (SQLite stores json.dumps(None) as the text 'null'), so both are checked.
    missing_features = or_(Event.features.is_(None), cast(Event.features, Text()) == "null")
    missing = session.scalars(
        select(Event.batch_id)
        .where(Event.batch_id.in_(wanted), missing_features)
        .distinct()
    ).all()
    recomputed = 0
    for batch_id in sorted(missing):
        rows = session.scalars(select(Event).where(Event.batch_id == batch_id)).all()
        if not rows:
            continue
        batch_row = session.get(LogBatchRow, batch_id)
        if batch_row is None:
            raise ValueError(f"events reference missing batch {batch_id}")
        if not batch_row.verified:
            raise ValueError(f"batch {batch_id} is not verified; it must have no stored events")
        batch = LogBatch.model_validate(batch_row.raw)
        computed = compute_batch_features(batch)
        by_id = {row.id: row for row in rows}
        for event_id, event_features in computed.items():
            row = by_id.get(event_id)
            if row is not None:
                row.features = event_features.model_dump(mode="json")
        recomputed += 1
    session.flush()
    return recomputed


def session_summaries_for_user(session: Session, user_id: str) -> list[SessionSummary]:
    """All sessions built from verified events of one user, ordered by start time."""
    rows = session.execute(
        select(Event, LogBatchRow)
        .join(LogBatchRow, Event.batch_id == LogBatchRow.id)
        .where(LogBatchRow.user_id == user_id, LogBatchRow.verified.is_(True))
        .order_by(Event.seq)
    ).all()
    ensure_event_features(session, {batch.id for _, batch in rows})

    first: dict[str, SessionSummary] = {}
    for event_row, batch_row in rows:
        if event_row.features is None:
            continue
        features = EventFeatures.model_validate(event_row.features)
        if features.session.session_id in first:
            continue
        first[features.session.session_id] = SessionSummary(
            batch_id=batch_row.id, **features.session.model_dump()
        )
    return sorted(first.values(), key=lambda summary: (summary.start, summary.session_id))
