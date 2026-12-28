"""Shared test builders: compact event specs -> a RuleContext with stored features.

Rules only ever see `RuleEvent`s built from stored `events.features`, so these
helpers build a small validated `LogBatch`, run the real `compute_batch_features`
and wrap the result exactly like `RuleContext.from_rows` does.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from sentinel.consent import create_consent
from sentinel.crypto import sha256_hex
from sentinel.features import compute_batch_features, parse_ts, session_summaries_for_user
from sentinel.generator import generate_batch
from sentinel.generator.mock_signer import MockRingsSigner
from sentinel.ingest import ingest_batch
from sentinel.models import Consent, Validation
from sentinel.rules.base import RuleContext, RuleEvent
from sentinel.schemas import LogBatch
from sentinel.validation import run_validation


def t(clock: str, day: int = 1, month: int = 11) -> str:
    """Timestamp helper: t('09:30:00') -> 2026-11-01T09:30:00Z."""
    return f"2026-{month:02d}-{day:02d}T{clock}Z"


def ev(
    session_id: str,
    event_type: str,
    start: str,
    end: str,
    *,
    difficulty: int = 1,
    success: bool | None = None,
    skill_tags: tuple[str, ...] | list[str] = (),
    artifact: str | None = None,
    actions: int | None = None,
    gap_cv_milli: int | None = None,
    gap_mean_ms: int = 1000,
) -> dict[str, Any]:
    """One event spec for `build_context` (defaults keep unrelated rules quiet)."""
    return {
        "session_id": session_id,
        "type": event_type,
        "started_at": start,
        "ended_at": end,
        "difficulty": difficulty,
        "success": success,
        "skill_tags": list(skill_tags),
        "artifact": artifact,
        "actions": actions,
        "gap_cv_milli": gap_cv_milli,
        "gap_mean_ms": gap_mean_ms,
    }


def build_batch(specs: list[dict[str, Any]]) -> LogBatch:
    """Validate event specs into a syntactically valid LogBatch (not signed)."""
    raw_events: list[dict[str, Any]] = []
    for index, spec in enumerate(specs, start=1):
        artifact: dict[str, Any] | None = None
        if spec.get("artifact") is not None:
            text: str = spec["artifact"]
            raw = text.encode("utf-8")
            artifact = {
                "kind": "note",
                "sha256": sha256_hex(raw),
                "size_bytes": len(raw),
                "text": text,
            }
        interaction: dict[str, Any] | None = None
        if spec.get("actions") is not None:
            interaction = {
                "actions": spec["actions"],
                "gap_mean_ms": spec.get("gap_mean_ms", 1000),
                "gap_cv_milli": spec.get("gap_cv_milli", 500)
                if spec.get("gap_cv_milli") is not None
                else 500,
            }
        outcome: dict[str, Any] | None = None
        if spec.get("success") is not None:
            outcome = {"success": spec["success"], "checks_passed": 1, "checks_total": 1}
        raw_events.append(
            {
                "event_id": f"e_{index:06d}",
                "session_id": spec["session_id"],
                "seq": index,
                "prev_hash": "test-prev",
                "type": spec["type"],
                "started_at": spec["started_at"],
                "ended_at": spec["ended_at"],
                "skill_tags": spec.get("skill_tags", []),
                "difficulty": spec.get("difficulty", 1),
                "interaction": interaction,
                "artifact": artifact,
                "outcome": outcome,
            }
        )
    return LogBatch.model_validate(
        {
            "batch_id": "b_test",
            "user_ref": "u_test",
            "events": raw_events,
            "chain_tip": "test-tip",
            "signer_kid": "rings-sim-1",
            "signature": "test-signature",
        }
    )


def context_from_batch(batch: LogBatch) -> RuleContext:
    """Run the real feature extractor on a validated LogBatch and wrap its events."""
    features = compute_batch_features(batch)
    rule_events = tuple(
        RuleEvent(
            event_id=event.event_id,
            session_id=event.session_id,
            seq=event.seq,
            type=event.type,
            started_at=parse_ts(event.started_at),
            ended_at=parse_ts(event.ended_at),
            artifact_sha=event.artifact.sha256 if event.artifact else None,
            artifact_text=event.artifact.text if event.artifact else None,
            features=features[event.event_id],
        )
        for event in batch.events
    )
    return RuleContext(events=rule_events)


def build_context(specs: list[dict[str, Any]]) -> RuleContext:
    """Validate specs into a LogBatch, compute features, and build a RuleContext."""
    return context_from_batch(build_batch(specs))


def context_from_signed_batch(batch: dict[str, Any]) -> RuleContext:
    """Same as build_context, for a full signed batch dict (e.g. from the generator)."""
    return context_from_batch(LogBatch.model_validate(batch))



def ingest_persona(
    session: Session, signer: MockRingsSigner, persona: str, seed: int = 7
) -> dict[str, Any]:
    """Generate, verify and store one persona batch; asserts it was verified."""
    batch = generate_batch(persona, seed, signer)
    result = ingest_batch(session, batch, signer.public_key)
    assert result.status == "verified", result.model_dump()
    return batch


def consent_for_user(
    session: Session,
    user_id: str,
    session_ids: list[str] | None = None,
    *,
    purpose: str = "Test validation",
    ttl_days: int = 7,
    now: Any = None,
) -> Consent:
    """Create a consent for all (or the given) sessions of a user."""
    if session_ids is None:
        session_ids = [
            summary.session_id for summary in session_summaries_for_user(session, user_id)
        ]
    return create_consent(
        session,
        user_id=user_id,
        session_ids=session_ids,
        purpose=purpose,
        ttl_days=ttl_days,
        now=now,
    )


def validation_for_persona(
    session: Session,
    signer: MockRingsSigner,
    persona: str,
    seed: int = 7,
    *,
    session_ids: list[str] | None = None,
    consent_now: Any = None,
    now: Any = None,
    ttl_days: int = 7,
    rules_version: str | None = None,
    settings: Any = None,
    llm_client: Any = None,
    agent_client: Any = None,
) -> Validation:
    """Ingest a persona batch, consent to its sessions and run the validation path."""
    batch = ingest_persona(session, signer, persona, seed)
    if session_ids is None:
        session_ids = [
            summary.session_id
            for summary in session_summaries_for_user(session, f"u_demo_{persona}")
            if summary.batch_id == batch["batch_id"]
        ]
    consent = consent_for_user(
        session,
        f"u_demo_{persona}",
        session_ids,
        ttl_days=ttl_days,
        now=consent_now,
    )
    return run_validation(
        session,
        consent.id,
        rules_version=rules_version,
        now=now,
        settings=settings,
        llm_client=llm_client,
        agent_client=agent_client,
    )
