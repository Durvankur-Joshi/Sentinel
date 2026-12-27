"""Feature extraction tests: exact numbers, overlaps, stored features and repair."""

from __future__ import annotations

import copy
from datetime import UTC

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from sentinel.features import (
    EventFeatures,
    SessionFeatures,
    compute_batch_features,
    ensure_event_features,
    format_ts,
    parse_ts,
    session_summaries_for_user,
    share_bp,
)
from sentinel.generator import generate_batch
from sentinel.generator.mock_signer import MockRingsSigner
from sentinel.ingest import ingest_batch
from sentinel.models import Event
from sentinel.schemas import LogBatch
from tests.helpers import build_batch, ev, t


def test_session_and_event_features_exact_numbers() -> None:
    batch = build_batch(
        [
            ev("s_a", "session_start", t("10:00:00"), t("10:00:00")),
            ev(
                "s_a",
                "task_completed",
                t("10:00:00"),
                t("10:05:00"),
                difficulty=2,
                success=True,
                skill_tags=("python",),
                artifact="first artifact text",
                actions=30,
                gap_cv_milli=400,
            ),
            ev("s_a", "idle", t("10:08:00"), t("10:10:00")),
            ev(
                "s_a",
                "task_completed",
                t("10:04:00"),
                t("10:08:00"),
                difficulty=1,
                success=False,
                skill_tags=("sql", "python"),
            ),
            ev("s_a", "session_end", t("10:10:00"), t("10:10:00")),
        ]
    )
    features = compute_batch_features(batch)
    assert set(features) == {event.event_id for event in batch.events}

    session = features["e_000001"].session
    assert isinstance(session, SessionFeatures)
    assert session.session_id == "s_a"
    assert (session.start, session.end, session.span_s) == (
        "2026-11-01T10:00:00Z",
        "2026-11-01T10:10:00Z",
        600,
    )
    assert session.events == 5
    assert session.completed == 2
    assert session.success == 1
    assert session.success_bp == 5000
    assert session.idle_s == 120
    assert session.idle_share_bp == 2000
    assert session.overlap_s == 60  # 10:04:00..10:05:00 shared by both tasks
    assert session.overlap_share_bp == 1000
    assert session.d1 == 1
    assert session.d1_share_bp == 5000
    assert (session.d1, session.work_s, session.max_difficulty) == (1, 540, 2)
    assert session.artifacts == 1
    assert session.skills == ["python", "sql"]
    # Every event of the session embeds the same aggregate numbers.
    for event_features in features.values():
        assert event_features.session == session

    task = features["e_000002"]
    assert isinstance(task, EventFeatures)
    assert task.duration_s == 300
    assert task.difficulty == 2
    assert task.skill_tags == ["python"]
    assert task.completed is True
    assert task.success is True
    assert task.actions == 30
    assert task.gap_cv_milli == 400
    assert task.gap_mean_ms == 1000
    assert task.artifact_chars == len("first artifact text")

    idle = features["e_000003"]
    assert idle.duration_s == 120
    assert idle.completed is False
    assert idle.success is None
    assert idle.actions is None
    assert idle.gap_cv_milli is None
    assert idle.artifact_chars == 0

    second_task = features["e_000004"]
    assert second_task.duration_s == 240
    assert second_task.completed is True
    assert second_task.success is False
    assert second_task.difficulty == 1
    assert second_task.skill_tags == ["sql", "python"]


def test_triple_overlap_is_counted_once() -> None:
    batch = build_batch(
        [
            ev("s_a", "session_start", t("09:00:00"), t("09:00:00")),
            ev("s_a", "task_completed", t("09:00:00"), t("09:01:40"), success=True),
            ev("s_a", "task_completed", t("09:00:20"), t("09:01:20"), success=True),
            ev("s_a", "task_completed", t("09:00:50"), t("09:02:00"), success=True),
            ev("s_a", "session_end", t("09:02:00"), t("09:02:00")),
        ]
    )
    session = compute_batch_features(batch)["e_000001"].session
    assert session.span_s == 120
    # Covered by 2+ events: 09:00:20..09:01:40 = 80 s (not the 110 s pair sum).
    assert session.overlap_s == 80
    assert session.overlap_share_bp == 6666


def test_back_to_back_events_do_not_overlap() -> None:
    batch = build_batch(
        [
            ev("s_a", "task_completed", t("09:00:00"), t("09:00:10"), success=True),
            ev("s_a", "task_completed", t("09:00:10"), t("09:00:20"), success=True),
        ]
    )
    session = compute_batch_features(batch)["e_000001"].session
    assert session.span_s == 20
    assert session.overlap_s == 0
    assert session.overlap_share_bp == 0


def test_session_span_falls_back_to_event_bounds_without_boundaries() -> None:
    batch = build_batch(
        [
            ev("s_a", "task_completed", t("10:00:00"), t("10:01:00"), success=True),
            ev("s_a", "task_completed", t("10:03:00"), t("10:04:00"), success=True),
        ]
    )
    session = compute_batch_features(batch)["e_000001"].session
    assert session.start == "2026-11-01T10:00:00Z"
    assert session.end == "2026-11-01T10:04:00Z"
    assert session.span_s == 240
    assert session.completed == 2
    assert session.success_bp == 10000
    assert session.idle_share_bp == 0
    assert session.d1_share_bp == 10000  # both default difficulty 1, completed
    assert session.artifacts == 0


def test_zero_completed_and_zero_span_use_zero_shares() -> None:
    batch = build_batch([ev("s_a", "idle", t("10:00:00"), t("10:00:00"))])
    features = compute_batch_features(batch)["e_000001"]
    session = features.session
    assert session.span_s == 0
    assert session.completed == 0
    assert session.success_bp == 0
    assert session.idle_share_bp == 0
    assert session.d1_share_bp == 0
    assert session.max_difficulty == 0
    assert features.duration_s == 0


def test_share_bp_is_integer_basis_points() -> None:
    assert share_bp(1, 3) == 3333
    assert share_bp(2, 3) == 6666
    assert share_bp(3, 3) == 10000
    assert share_bp(0, 0) == 0
    assert share_bp(0, 10) == 0
    assert share_bp(5, -1) == 0


def test_timestamp_helpers_roundtrip_and_reject_naive() -> None:
    parsed = parse_ts("2026-11-01T10:00:00Z")
    assert parsed.tzinfo is UTC
    assert format_ts(parsed) == "2026-11-01T10:00:00Z"
    with pytest.raises(ValueError):
        format_ts(parsed.replace(tzinfo=None))
    with pytest.raises(ValueError):
        parse_ts("2026-11-01 10:00:00")


def test_ingest_stores_features_and_unverifiable_stores_no_events(
    session: Session, signer: MockRingsSigner, genuine_batch: dict
) -> None:
    result = ingest_batch(session, genuine_batch, signer.public_key)
    assert result.status == "verified"
    rows = session.scalars(select(Event).where(Event.batch_id == result.batch_id)).all()
    assert len(rows) == result.event_count
    parsed = LogBatch.model_validate(genuine_batch)
    expected = compute_batch_features(parsed)
    assert all(row.features is not None for row in rows)
    for row in rows:
        assert row.features == expected[row.id].model_dump(mode="json")

    tampered = copy.deepcopy(genuine_batch)
    tampered["batch_id"] = "b_tampered_0001"
    artifact_event = next(event for event in tampered["events"] if event["artifact"])
    artifact_event["artifact"]["text"] = "edited after signing"
    tampered_result = ingest_batch(session, tampered, signer.public_key)
    assert tampered_result.status == "unverifiable"
    tampered_rows = session.scalars(
        select(Event).where(Event.batch_id == tampered_result.batch_id)
    ).all()
    assert tampered_rows == []


def test_ensure_event_features_repairs_missing_rows(
    session: Session, signer: MockRingsSigner, genuine_batch: dict
) -> None:
    result = ingest_batch(session, genuine_batch, signer.public_key)
    expected = compute_batch_features(LogBatch.model_validate(genuine_batch))

    session.execute(update(Event).values(features=None))
    session.flush()
    session.expire_all()

    repaired = ensure_event_features(session, [result.batch_id])
    assert repaired == 1
    rows = session.scalars(select(Event).where(Event.batch_id == result.batch_id)).all()
    assert all(row.features is not None for row in rows)
    for row in rows:
        assert row.features == expected[row.id].model_dump(mode="json")

    # Running again is a no-op.
    assert ensure_event_features(session, [result.batch_id]) == 0


def test_session_summaries_repair_features_and_are_scoped_to_user(
    session: Session, signer: MockRingsSigner
) -> None:
    genuine = generate_batch("genuine", 0, signer)
    padded = generate_batch("padded", 0, signer)
    genuine_result = ingest_batch(session, genuine, signer.public_key)
    padded_result = ingest_batch(session, padded, signer.public_key)

    session.execute(update(Event).values(features=None))
    session.flush()
    session.expire_all()

    genuine_summaries = session_summaries_for_user(session, "u_demo_genuine")
    assert genuine_summaries
    assert all(
        summary.session_id.startswith(f"s_{genuine['batch_id'][2:]}_")
        for summary in genuine_summaries
    )
    assert len(genuine_summaries) == len(
        {event["session_id"] for event in genuine["events"]}
    )
    assert [summary.start for summary in genuine_summaries] == sorted(
        summary.start for summary in genuine_summaries
    )
    assert {
        event["session_id"] for event in genuine["events"]
    } == {summary.session_id for summary in genuine_summaries}
    first = genuine_summaries[0]
    assert first.batch_id == genuine_result.batch_id
    assert first.span_s >= 0
    assert 0 <= first.success_bp <= 10000
    assert first.events >= 1

    padded_summaries = session_summaries_for_user(session, "u_demo_padded")
    assert padded_summaries
    assert all(
        summary.batch_id == padded_result.batch_id for summary in padded_summaries
    )
    assert not (
        {summary.session_id for summary in genuine_summaries}
        & {summary.session_id for summary in padded_summaries}
    )
    assert session_summaries_for_user(session, "u_nobody") == []

    # The repair pass refilled every stored event, not only the first sessions.
    stored = session.scalars(select(Event)).all()
    assert all(row.features is not None for row in stored)


def test_ingest_into_separate_factories_keeps_namespaced_ids(
    session_factory: sessionmaker[Session], signer: MockRingsSigner
) -> None:
    from sentinel.db import session_scope

    with session_scope(session_factory) as first:
        a = ingest_batch(first, generate_batch("genuine", 3, signer), signer.public_key)
    with session_scope(session_factory) as second:
        b = ingest_batch(second, generate_batch("genuine", 4, signer), signer.public_key)
    assert a.batch_id != b.batch_id
    with session_scope(session_factory) as check:
        summaries = session_summaries_for_user(check, "u_demo_genuine")
        assert len({summary.batch_id for summary in summaries}) == 2
        assert len({summary.session_id for summary in summaries}) == len(summaries)
