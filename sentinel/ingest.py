"""Batch ingest: the four integrity checks and storage (spec sections 7.1 and 15).

Checks:
1. batch_signature — ES256 over canon(batch minus signature) with the Rings source key.
2. hash_chain      — genesis link, prev_hash links, strict seq order, unique ids, chain_tip.
3. timestamps      — ISO-8601 UTC, end >= start, not in the future, inside session bounds.
4. artifact_hash   — artifact.sha256 and size_bytes match artifact.text.

A batch passes only if all four pass. Otherwise its status is `unverifiable`:
the batch row is stored with verified=False and no events are stored, so
unverified data can never reach validation.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from cryptography.hazmat.primitives.asymmetric import ec
from pydantic import ValidationError
from sqlalchemy.orm import Session

from sentinel.canon import CanonError, canon
from sentinel.constants import GENESIS_PREV_HASH
from sentinel.crypto import b64u, sha256, sha256_hex, verify_es256
from sentinel.db import utc_now_iso, write_audit
from sentinel.features import compute_batch_features
from sentinel.models import Event, User
from sentinel.models import LogBatch as LogBatchRow
from sentinel.schemas import CheckResult, IngestResult, IntegrityStatus, LogBatch
from sentinel.sources.synthetic import synthetic_profile

CHECK_NAMES: tuple[str, ...] = (
    "batch_signature",
    "hash_chain",
    "timestamps",
    "artifact_hash",
)
TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
MIN_TIMESTAMP = datetime(2020, 1, 1, tzinfo=UTC)
MAX_CLOCK_SKEW = timedelta(minutes=5)


class DuplicateBatchError(ValueError):
    """Raised when a batch id has already been ingested (API maps this to 409)."""


def _result(name: str, ok: bool, detail: str) -> CheckResult:
    return CheckResult(name=name, ok=ok, detail=detail)


def _parse_utc(text: str) -> datetime | None:
    if not isinstance(text, str):
        return None
    try:
        parsed = datetime.strptime(text, TIMESTAMP_FORMAT)
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC)


def _check_signature(raw: Any, source_public_key: ec.EllipticCurvePublicKey) -> CheckResult:
    name = "batch_signature"
    if not isinstance(raw, dict):
        return _result(name, False, "batch is not a JSON object")
    signature = raw.get("signature")
    if not isinstance(signature, str) or not signature:
        return _result(name, False, "missing batch signature")
    unsigned = {key: value for key, value in raw.items() if key != "signature"}
    try:
        message = canon(unsigned)
    except CanonError as exc:
        return _result(name, False, f"batch cannot be canonicalised: {exc}")
    if verify_es256(source_public_key, message, signature):
        return _result(name, True, "ES256 batch signature valid")
    return _result(name, False, "batch signature invalid for this source key")


def _check_hash_chain(raw: dict[str, Any], batch: LogBatch) -> CheckResult:
    name = "hash_chain"
    if not batch.events:
        return _result(name, False, "batch has no events")
    raw_events = raw.get("events")
    if not isinstance(raw_events, list) or len(raw_events) != len(batch.events):
        return _result(name, False, "raw events do not match the validated schema")

    expected_prev = GENESIS_PREV_HASH
    previous_seq: int | None = None
    seen_ids: set[str] = set()
    for index, event in enumerate(batch.events):
        if event.event_id in seen_ids:
            return _result(name, False, f"duplicate event_id {event.event_id}")
        seen_ids.add(event.event_id)
        if previous_seq is not None and event.seq <= previous_seq:
            return _result(
                name,
                False,
                f"event {event.event_id}: seq {event.seq} is not strictly increasing "
                f"after {previous_seq} (reordered or duplicated)",
            )
        if event.prev_hash != expected_prev:
            return _result(
                name,
                False,
                f"event {event.event_id}: prev_hash does not match the previous event "
                "(edited, removed or reordered)",
            )
        try:
            expected_prev = b64u(sha256(canon(raw_events[index])))
        except CanonError as exc:
            return _result(name, False, f"event {event.event_id}: cannot be canonicalised: {exc}")
        previous_seq = event.seq

    if raw.get("chain_tip") != expected_prev:
        return _result(
            name, False, "chain_tip does not match the hash of the last event"
        )
    return _result(
        name, True, f"{len(batch.events)} events chained; chain_tip matches the last event"
    )


def _check_timestamps(batch: LogBatch, now: datetime | None) -> CheckResult:
    name = "timestamps"
    if not batch.events:
        return _result(name, False, "batch has no events")
    current = now if now is not None else datetime.now(UTC)
    if current.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    deadline = current + MAX_CLOCK_SKEW

    starts: dict[str, datetime] = {}
    ends: dict[str, datetime] = {}
    session_start: dict[str, datetime] = {}
    session_end: dict[str, datetime] = {}
    for event in batch.events:
        start = _parse_utc(event.started_at)
        end = _parse_utc(event.ended_at)
        if start is None or end is None:
            return _result(
                name,
                False,
                f"event {event.event_id}: timestamps must be YYYY-MM-DDTHH:MM:SSZ",
            )
        if end < start:
            return _result(
                name, False, f"event {event.event_id}: ended_at is before started_at"
            )
        if start < MIN_TIMESTAMP:
            return _result(name, False, f"event {event.event_id}: timestamp is too old")
        if end > deadline:
            return _result(name, False, f"event {event.event_id}: timestamp is in the future")
        starts[event.event_id] = start
        ends[event.event_id] = end
        if event.type == "session_start":
            known = session_start.get(event.session_id)
            session_start[event.session_id] = start if known is None else min(known, start)
        elif event.type == "session_end":
            known = session_end.get(event.session_id)
            session_end[event.session_id] = end if known is None else max(known, end)

    for event in batch.events:
        lower = session_start.get(event.session_id)
        upper = session_end.get(event.session_id)
        if lower is not None and starts[event.event_id] < lower:
            return _result(
                name,
                False,
                f"event {event.event_id}: starts before its session_start",
            )
        if upper is not None and ends[event.event_id] > upper:
            return _result(
                name,
                False,
                f"event {event.event_id}: ends after its session_end",
            )
    return _result(name, True, f"{len(batch.events)} event timestamps are valid UTC and ordered")


def _check_artifacts(batch: LogBatch) -> CheckResult:
    name = "artifact_hash"
    checked = 0
    for event in batch.events:
        artifact = event.artifact
        if artifact is None:
            continue
        checked += 1
        raw = artifact.text.encode("utf-8")
        if sha256_hex(raw) != artifact.sha256:
            return _result(
                name,
                False,
                f"event {event.event_id}: artifact sha256 does not match artifact text",
            )
        if len(raw) != artifact.size_bytes:
            return _result(
                name,
                False,
                f"event {event.event_id}: artifact size_bytes {artifact.size_bytes} "
                f"does not match actual byte length {len(raw)}",
            )
    return _result(name, True, f"{checked} artifacts match their sha256 and size_bytes")


def verify_batch_integrity(
    raw: Any,
    source_public_key: ec.EllipticCurvePublicKey,
    *,
    now: datetime | None = None,
) -> list[CheckResult]:
    """Run the four integrity checks (spec section 15) and return one result each."""
    checks: list[CheckResult] = [_check_signature(raw, source_public_key)]
    if not isinstance(raw, dict):
        for name in CHECK_NAMES[1:]:
            checks.append(_result(name, False, "batch is not a JSON object"))
        return checks
    try:
        batch = LogBatch.model_validate(raw)
    except ValidationError as exc:
        first = exc.errors()[0]
        location = ".".join(str(part) for part in first.get("loc", ())) or "batch"
        detail = f"schema invalid at {location}: {first.get('msg', 'invalid')}"
        for name in CHECK_NAMES[1:]:
            checks.append(_result(name, False, detail))
        return checks
    checks.append(_check_hash_chain(raw, batch))
    checks.append(_check_timestamps(batch, now))
    checks.append(_check_artifacts(batch))
    return checks


def _placeholder_profile(user_ref: str) -> tuple[str, str | None]:
    """Synthetic display name/college for a new user row (see sources/synthetic.py)."""
    prefix = "u_demo_"
    if user_ref.startswith(prefix):
        persona = user_ref[len(prefix) :]
        try:
            profile = synthetic_profile(persona)
        except ValueError:
            pass
        else:
            return profile["display_name"], profile["college"]
    # [ASSUMPTION] Unknown workers get a neutral placeholder until a profile exists.
    return user_ref, None


def ingest_batch(
    session: Session,
    raw: Any,
    source_public_key: ec.EllipticCurvePublicKey,
    *,
    now: datetime | None = None,
) -> IngestResult:
    """Verify and store one batch. The caller owns the transaction (commit/rollback).

    Raises DuplicateBatchError if a schema-valid batch id is already stored.
    """
    checks = verify_batch_integrity(raw, source_public_key, now=now)
    verified = all(check.ok for check in checks)
    status: IntegrityStatus = "verified" if verified else "unverifiable"

    batch: LogBatch | None = None
    if isinstance(raw, dict):
        try:
            batch = LogBatch.model_validate(raw)
        except ValidationError:
            batch = None

    batch_id = raw.get("batch_id") if isinstance(raw, dict) else None
    user_id = raw.get("user_ref") if isinstance(raw, dict) else None
    batch_id_text = batch_id if isinstance(batch_id, str) and batch_id else ""
    user_id_text = user_id if isinstance(user_id, str) and user_id else ""

    stored = False
    event_count = 0
    if batch is not None:
        if session.get(LogBatchRow, batch.batch_id) is not None:
            raise DuplicateBatchError(f"batch {batch.batch_id} has already been ingested")

        user = session.get(User, batch.user_ref)
        if user is None:
            display_name, college = _placeholder_profile(batch.user_ref)
            user = User(
                id=batch.user_ref,
                display_name=display_name,
                college=college,
                holder_jwk=None,
            )
            session.add(user)
            session.flush()

        session.add(
            LogBatchRow(
                id=batch.batch_id,
                user_id=batch.user_ref,
                chain_tip=batch.chain_tip,
                signer_kid=batch.signer_kid,
                verified=verified,
                raw=raw,
            )
        )
        session.flush()
        stored = True
        event_count = len(batch.events)
        if verified:
            # Features are computed once here, per session, and stored with every event
            # (spec 6.3); the rule engine reads them instead of recomputing.
            feature_map = compute_batch_features(batch)
            for event in batch.events:
                session.add(
                    Event(
                        id=event.event_id,
                        batch_id=batch.batch_id,
                        session_id=event.session_id,
                        seq=event.seq,
                        type=event.type,
                        started_at=event.started_at,
                        ended_at=event.ended_at,
                        features=feature_map[event.event_id].model_dump(mode="json"),
                        artifact_sha=event.artifact.sha256 if event.artifact else None,
                        artifact_text=event.artifact.text if event.artifact else None,
                    )
                )

    write_audit(
        session,
        actor="ingest",
        action=f"ingest.{status}",
        ref=batch_id_text or None,
        detail={
            "checks": [check.model_dump() for check in checks],
            "event_count": event_count,
            "stored": stored,
        },
        ts=utc_now_iso(now) if now is not None else None,
    )
    session.flush()

    return IngestResult(
        batch_id=batch_id_text,
        user_id=user_id_text,
        status=status,
        checks=checks,
        event_count=event_count,
        stored=stored,
    )
