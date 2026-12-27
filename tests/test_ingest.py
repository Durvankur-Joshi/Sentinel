"""Ingest tests: genuine batches ingest; any tampering becomes `unverifiable`."""

from __future__ import annotations

import copy
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from sentinel.canon import canon
from sentinel.constants import GENESIS_PREV_HASH
from sentinel.crypto import b64u, sha256
from sentinel.db import session_scope
from sentinel.generator import MockRingsSigner, generate_batch
from sentinel.ingest import CHECK_NAMES, DuplicateBatchError, ingest_batch
from sentinel.keys import generate_private_key
from sentinel.models import AuditLog, Event, User
from sentinel.models import LogBatch as LogBatchRow
from sentinel.schemas import IngestResult

TS_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def _parse(text: str) -> datetime:
    return datetime.strptime(text, TS_FORMAT).replace(tzinfo=UTC)


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime(TS_FORMAT)


def _failed(result: IngestResult) -> set[str]:
    return {check.name for check in result.checks if not check.ok}


def _task_index(batch: dict[str, Any]) -> int:
    return next(i for i, event in enumerate(batch["events"]) if event["artifact"] is not None)


def _resigned_chain(
    batch: dict[str, Any],
    signer: MockRingsSigner,
    mutate: Callable[[dict[str, Any]], None],
) -> dict[str, Any]:
    """Apply `mutate`, then rebuild the hash chain and re-sign with the real source key.

    Models an attacker (or buggy exporter) who holds the source key but cannot
    make edited, removed or reordered events chain correctly.
    """
    mutated = copy.deepcopy(batch)
    mutate(mutated)
    prev = GENESIS_PREV_HASH
    for index, event in enumerate(mutated["events"], start=1):
        event["seq"] = index
        event["prev_hash"] = prev
        prev = b64u(sha256(canon(event)))
    mutated["chain_tip"] = prev
    mutated["signature"] = signer.sign_batch(mutated)
    return mutated


def _assert_unverifiable_stored(session: Session, result: IngestResult) -> None:
    assert result.status == "unverifiable"
    assert result.stored is True
    row = session.get(LogBatchRow, result.batch_id)
    assert row is not None
    assert row.verified is False
    assert session.scalars(select(Event).where(Event.batch_id == result.batch_id)).all() == []
    audit = session.scalars(select(AuditLog).order_by(AuditLog.id.desc())).first()
    assert audit is not None
    assert audit.action == "ingest.unverifiable"
    assert audit.ref == result.batch_id
    assert [item["name"] for item in audit.detail["checks"]] == list(CHECK_NAMES)


# --- genuine batches ---------------------------------------------------------


def test_genuine_batch_ingests_as_verified(
    session: Session, signer: MockRingsSigner, genuine_batch: dict[str, Any]
) -> None:
    result = ingest_batch(session, genuine_batch, signer.public_key)
    assert result.status == "verified"
    assert result.stored is True
    assert [check.name for check in result.checks] == list(CHECK_NAMES)
    assert all(check.ok for check in result.checks)
    assert result.event_count == len(genuine_batch["events"])
    assert result.user_id == "u_demo_genuine"

    row = session.get(LogBatchRow, genuine_batch["batch_id"])
    assert row is not None
    assert row.verified is True
    assert row.chain_tip == genuine_batch["chain_tip"]
    assert row.signer_kid == "rings-sim-1"
    assert row.raw == genuine_batch

    events = session.scalars(
        select(Event).where(Event.batch_id == genuine_batch["batch_id"]).order_by(Event.seq)
    ).all()
    assert len(events) == len(genuine_batch["events"])
    assert [event.seq for event in events] == list(range(1, len(events) + 1))
    with_artifact = [event for event in events if event.artifact_sha is not None]
    assert with_artifact
    assert all(event.artifact_text for event in with_artifact)

    user = session.get(User, "u_demo_genuine")
    assert user is not None
    assert user.display_name == "Meera Synthetic"
    assert user.college == "Synthetic Institute of Technology, Pune"

    audits = session.scalars(select(AuditLog).order_by(AuditLog.id)).all()
    assert len(audits) == 1
    assert audits[0].action == "ingest.verified"
    assert audits[0].actor == "ingest"
    assert audits[0].ref == genuine_batch["batch_id"]
    assert audits[0].detail["event_count"] == len(genuine_batch["events"])
    assert audits[0].detail["stored"] is True
    assert [item["name"] for item in audits[0].detail["checks"]] == list(CHECK_NAMES)


@pytest.mark.parametrize("persona", ["genuine", "padded", "scripted_fake"])
def test_every_persona_batch_is_integrity_valid(
    session: Session, signer: MockRingsSigner, persona: str
) -> None:
    batch = generate_batch(persona, 4, signer)
    result = ingest_batch(session, batch, signer.public_key)
    assert result.status == "verified"
    assert all(check.ok for check in result.checks)
    assert result.event_count == len(batch["events"])


# --- tampering without re-signing --------------------------------------------


def _mutate_without_rechain(kind: str, batch: dict[str, Any]) -> dict[str, Any]:
    mutated = copy.deepcopy(batch)
    events = mutated["events"]
    if kind == "edit_difficulty":
        index = _task_index(mutated)
        events[index]["difficulty"] = 1 if events[index]["difficulty"] != 1 else 2
    elif kind == "edit_artifact_text":
        index = _task_index(mutated)
        events[index]["artifact"]["text"] += " Edited after the fact."
    elif kind == "remove_middle":
        del events[10]
    elif kind == "remove_first":
        del events[0]
    elif kind == "remove_last":
        del events[-1]
    elif kind == "reorder_swap":
        events[5], events[6] = events[6], events[5]
    elif kind == "reorder_first_to_end":
        events.append(events.pop(0))
    else:  # pragma: no cover - guards against typos in parametrization
        raise AssertionError(f"unknown tamper kind {kind}")
    return mutated


TAMPER_KINDS = [
    "edit_difficulty",
    "edit_artifact_text",
    "remove_middle",
    "remove_first",
    "remove_last",
    "reorder_swap",
    "reorder_first_to_end",
]


@pytest.mark.parametrize("kind", TAMPER_KINDS)
def test_tampered_batch_without_resign_is_unverifiable(
    session: Session,
    signer: MockRingsSigner,
    genuine_batch: dict[str, Any],
    kind: str,
) -> None:
    batch = _mutate_without_rechain(kind, genuine_batch)
    result = ingest_batch(session, batch, signer.public_key)
    failed = _failed(result)
    assert {"batch_signature", "hash_chain"} <= failed
    if kind == "edit_artifact_text":
        assert "artifact_hash" in failed
    _assert_unverifiable_stored(session, result)


@pytest.mark.parametrize("kind", TAMPER_KINDS)
def test_tampered_batch_even_if_resigned_fails_hash_chain(
    session: Session,
    signer: MockRingsSigner,
    genuine_batch: dict[str, Any],
    kind: str,
) -> None:
    """Even with a valid source signature, an edited/removed/reordered chain fails."""
    batch = _mutate_without_rechain(kind, genuine_batch)
    batch["signature"] = signer.sign_batch(batch)
    result = ingest_batch(session, batch, signer.public_key)
    assert result.checks[0].ok is True  # batch_signature passes
    expected = {"hash_chain", "artifact_hash"} if kind == "edit_artifact_text" else {"hash_chain"}
    assert _failed(result) == expected
    _assert_unverifiable_stored(session, result)


def test_chain_tip_only_tamper_resigned_fails_hash_chain(
    session: Session, signer: MockRingsSigner, genuine_batch: dict[str, Any]
) -> None:
    batch = copy.deepcopy(genuine_batch)
    batch["chain_tip"] = b64u(b"\x00" * 32)
    batch["signature"] = signer.sign_batch(batch)
    result = ingest_batch(session, batch, signer.public_key)
    assert _failed(result) == {"hash_chain"}
    assert "chain_tip" in result.checks[1].detail
    _assert_unverifiable_stored(session, result)


# --- timestamp integrity (valid chain and signature, bad timestamps) ---------


def test_event_ending_before_it_starts_fails_timestamps(
    session: Session, signer: MockRingsSigner, genuine_batch: dict[str, Any]
) -> None:
    def mutate(batch: dict[str, Any]) -> None:
        index = _task_index(batch)
        start = _parse(batch["events"][index]["started_at"])
        batch["events"][index]["ended_at"] = _iso(start - timedelta(seconds=1))

    batch = _resigned_chain(genuine_batch, signer, mutate)
    result = ingest_batch(session, batch, signer.public_key)
    assert _failed(result) == {"timestamps"}
    assert "before started_at" in result.checks[2].detail
    _assert_unverifiable_stored(session, result)


def test_non_utc_timestamp_format_fails_timestamps(
    session: Session, signer: MockRingsSigner, genuine_batch: dict[str, Any]
) -> None:
    def mutate(batch: dict[str, Any]) -> None:
        index = _task_index(batch)
        batch["events"][index]["started_at"] = batch["events"][index]["started_at"].replace(
            "T", " "
        ).rstrip("Z")

    batch = _resigned_chain(genuine_batch, signer, mutate)
    result = ingest_batch(session, batch, signer.public_key)
    assert _failed(result) == {"timestamps"}
    assert "YYYY-MM-DDTHH:MM:SSZ" in result.checks[2].detail
    _assert_unverifiable_stored(session, result)


def test_future_timestamp_fails_timestamps(
    session: Session, signer: MockRingsSigner, genuine_batch: dict[str, Any]
) -> None:
    def mutate(batch: dict[str, Any]) -> None:
        index = _task_index(batch)
        batch["events"][index]["started_at"] = "2030-01-01T00:00:00Z"
        batch["events"][index]["ended_at"] = "2030-01-01T00:01:00Z"

    batch = _resigned_chain(genuine_batch, signer, mutate)
    result = ingest_batch(session, batch, signer.public_key)
    assert _failed(result) == {"timestamps"}
    assert "future" in result.checks[2].detail
    _assert_unverifiable_stored(session, result)


def test_timestamp_outside_session_bounds_fails_timestamps(
    session: Session, signer: MockRingsSigner, genuine_batch: dict[str, Any]
) -> None:
    def mutate(batch: dict[str, Any]) -> None:
        index = _task_index(batch)
        shift = timedelta(days=-1)
        batch["events"][index]["started_at"] = _iso(
            _parse(batch["events"][index]["started_at"]) + shift
        )
        batch["events"][index]["ended_at"] = _iso(
            _parse(batch["events"][index]["ended_at"]) + shift
        )

    batch = _resigned_chain(genuine_batch, signer, mutate)
    result = ingest_batch(session, batch, signer.public_key)
    assert _failed(result) == {"timestamps"}
    assert "session_start" in result.checks[2].detail
    _assert_unverifiable_stored(session, result)


def test_future_check_uses_now_parameter(
    session: Session, signer: MockRingsSigner, genuine_batch: dict[str, Any]
) -> None:
    too_early = datetime(2026, 11, 1, tzinfo=UTC)  # window starts 2026-11-03
    result = ingest_batch(session, genuine_batch, signer.public_key, now=too_early)
    assert _failed(result) == {"timestamps"}
    assert "future" in result.checks[2].detail


# --- artifact integrity (valid chain and signature, bad artifact) ------------


@pytest.mark.parametrize("kind", ["text", "size", "sha"])
def test_artifact_mismatch_fails_artifact_hash(
    session: Session,
    signer: MockRingsSigner,
    genuine_batch: dict[str, Any],
    kind: str,
) -> None:
    def mutate(batch: dict[str, Any]) -> None:
        index = _task_index(batch)
        artifact = batch["events"][index]["artifact"]
        if kind == "text":
            artifact["text"] += " An extra sentence added after signing."
        elif kind == "size":
            artifact["size_bytes"] += 1
        else:
            artifact["sha256"] = "0" * 64

    batch = _resigned_chain(genuine_batch, signer, mutate)
    result = ingest_batch(session, batch, signer.public_key)
    assert [check.ok for check in result.checks] == [True, True, True, False]
    assert _failed(result) == {"artifact_hash"}
    _assert_unverifiable_stored(session, result)


# --- signature, schema and duplicate handling --------------------------------


def test_batch_checked_against_wrong_source_key_fails_signature(
    session: Session, genuine_batch: dict[str, Any]
) -> None:
    wrong_public_key = generate_private_key().public_key()
    result = ingest_batch(session, genuine_batch, wrong_public_key)
    assert _failed(result) == {"batch_signature"}
    _assert_unverifiable_stored(session, result)


def test_garbage_signature_fails_only_signature(
    session: Session, signer: MockRingsSigner, genuine_batch: dict[str, Any]
) -> None:
    batch = copy.deepcopy(genuine_batch)
    batch["signature"] = b64u(b"\x00" * 64)
    result = ingest_batch(session, batch, signer.public_key)
    assert _failed(result) == {"batch_signature"}
    _assert_unverifiable_stored(session, result)


def test_signed_but_schema_invalid_batch_is_unverifiable_and_not_stored(
    session: Session, signer: MockRingsSigner, genuine_batch: dict[str, Any]
) -> None:
    batch = copy.deepcopy(genuine_batch)
    batch["unexpected"] = "field"
    batch["signature"] = signer.sign_batch(batch)
    result = ingest_batch(session, batch, signer.public_key)
    assert result.status == "unverifiable"
    assert result.stored is False
    assert result.checks[0].ok is True  # signature is valid over the malformed batch
    assert all(not check.ok for check in result.checks[1:])
    assert session.scalars(select(LogBatchRow)).all() == []
    assert session.scalars(select(Event)).all() == []
    audit = session.scalars(select(AuditLog).order_by(AuditLog.id.desc())).first()
    assert audit is not None and audit.action == "ingest.unverifiable"


@pytest.mark.parametrize("bad", [[], "not a batch", 42, None, {}, {"batch_id": "b_x"}])
def test_malformed_batch_is_unverifiable_and_not_stored(
    session: Session, signer: MockRingsSigner, bad: Any
) -> None:
    result = ingest_batch(session, bad, signer.public_key)
    assert result.status == "unverifiable"
    assert result.stored is False
    assert session.scalars(select(LogBatchRow)).all() == []
    assert session.scalars(select(Event)).all() == []
    audit = session.scalars(select(AuditLog).order_by(AuditLog.id.desc())).first()
    assert audit is not None and audit.action == "ingest.unverifiable"


def test_non_canonicalisable_batch_with_float_is_unverifiable(
    session: Session, signer: MockRingsSigner, genuine_batch: dict[str, Any]
) -> None:
    batch = copy.deepcopy(genuine_batch)
    index = _task_index(batch)
    batch["events"][index]["difficulty"] = 2.0  # float: rejected by canon and by schema
    result = ingest_batch(session, batch, signer.public_key)
    assert result.status == "unverifiable"
    assert "floats are not allowed" in result.checks[0].detail
    assert result.stored is False


def test_duplicate_batch_is_rejected(
    session_factory: sessionmaker[Session],
    signer: MockRingsSigner,
    genuine_batch: dict[str, Any],
) -> None:
    with session_scope(session_factory) as first:
        result = ingest_batch(first, genuine_batch, signer.public_key)
        assert result.status == "verified" and result.stored is True
    with session_scope(session_factory) as second:
        with pytest.raises(DuplicateBatchError):
            ingest_batch(second, genuine_batch, signer.public_key)
    with session_scope(session_factory) as check:
        assert len(check.scalars(select(LogBatchRow)).all()) == 1
        assert len(check.scalars(select(Event)).all()) == len(genuine_batch["events"])
        assert len(check.scalars(select(User)).all()) == 1
        assert len(check.scalars(select(AuditLog)).all()) == 1
