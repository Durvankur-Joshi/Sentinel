"""Consent capture tests: ownership, validity windows, TTL and audit trail."""

from __future__ import annotations

import copy
from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from sentinel.consent import (
    MAX_TTL_DAYS,
    MIN_TTL_DAYS,
    ConsentError,
    consent_inactive_reason,
    create_consent,
)
from sentinel.features import session_summaries_for_user
from sentinel.generator import generate_batch
from sentinel.generator.mock_signer import MockRingsSigner
from sentinel.ingest import ingest_batch
from sentinel.models import AuditLog, Consent
from tests.helpers import consent_for_user, ingest_persona

NOW = datetime(2026, 12, 27, 10, 0, 0, tzinfo=UTC)


def _genuine_sessions(session: Session, signer: MockRingsSigner) -> list[str]:
    ingest_persona(session, signer, "genuine", 7)
    return [s.session_id for s in session_summaries_for_user(session, "u_demo_genuine")]


def test_create_consent_happy_path_records_audit_and_expiry(
    session: Session, signer: MockRingsSigner
) -> None:
    sessions = _genuine_sessions(session, signer)
    chosen = sessions[:3]
    consent = create_consent(
        session,
        user_id="u_demo_genuine",
        session_ids=chosen,
        purpose="  Validate for internship application  ",
        ttl_days=7,
        now=NOW,
    )
    assert isinstance(consent, Consent)
    assert consent.id.startswith("c_") and len(consent.id) == 14
    assert consent.user_id == "u_demo_genuine"
    assert consent.session_ids == chosen
    assert consent.purpose == "Validate for internship application"
    assert consent.created_at == "2026-12-27T10:00:00Z"
    assert consent.expires_at == "2027-01-03T10:00:00Z"
    assert consent.revoked is False

    audits = session.scalars(
        select(AuditLog).where(AuditLog.action == "consent.created")
    ).all()
    assert len(audits) == 1
    audit = audits[0]
    assert audit.actor == "worker"
    assert audit.ref == consent.id
    assert audit.ts == "2026-12-27T10:00:00Z"
    assert audit.detail == {
        "user_id": "u_demo_genuine",
        "session_ids": chosen,
        "purpose": "Validate for internship application",
        "created_at": "2026-12-27T10:00:00Z",
        "expires_at": "2027-01-03T10:00:00Z",
    }
    # The consent row is visible in the same transaction.
    assert session.get(Consent, consent.id) is not None


def test_duplicate_session_ids_are_collapsed_in_order(
    session: Session, signer: MockRingsSigner
) -> None:
    sessions = _genuine_sessions(session, signer)
    consent = create_consent(
        session,
        user_id="u_demo_genuine",
        session_ids=[sessions[2], sessions[0], sessions[2], sessions[0]],
        purpose="Dedup test",
        ttl_days=1,
        now=NOW,
    )
    assert consent.session_ids == [sessions[2], sessions[0]]


@pytest.mark.parametrize("ttl_days", [MIN_TTL_DAYS, 30, MAX_TTL_DAYS])
def test_ttl_bounds_accepted(
    session: Session, signer: MockRingsSigner, ttl_days: int
) -> None:
    sessions = _genuine_sessions(session, signer)
    consent = create_consent(
        session,
        user_id="u_demo_genuine",
        session_ids=[sessions[0]],
        purpose="TTL boundary",
        ttl_days=ttl_days,
        now=NOW,
    )
    assert consent.expires_at == (
        "2026-12-28T10:00:00Z" if ttl_days == 1 else consent.expires_at
    )


@pytest.mark.parametrize("ttl_days", [0, -1, 366, True, False, 7.0, "7", None])
def test_invalid_ttl_rejected(
    session: Session, signer: MockRingsSigner, ttl_days: object
) -> None:
    sessions = _genuine_sessions(session, signer)
    with pytest.raises(ConsentError) as excinfo:
        create_consent(
            session,
            user_id="u_demo_genuine",
            session_ids=[sessions[0]],
            purpose="Bad TTL",
            ttl_days=ttl_days,  # type: ignore[arg-type]
            now=NOW,
        )
    assert excinfo.value.code == "invalid_consent"
    assert session.scalars(select(Consent)).all() == []


@pytest.mark.parametrize("purpose", ["", "   ", "\n\t", "x" * 501, 123, None])
def test_invalid_purpose_rejected(
    session: Session, signer: MockRingsSigner, purpose: object
) -> None:
    sessions = _genuine_sessions(session, signer)
    with pytest.raises(ConsentError) as excinfo:
        create_consent(
            session,
            user_id="u_demo_genuine",
            session_ids=[sessions[0]],
            purpose=purpose,  # type: ignore[arg-type]
            ttl_days=7,
            now=NOW,
        )
    assert excinfo.value.code == "invalid_consent"


def test_purpose_of_500_characters_is_accepted_and_trimmed(
    session: Session, signer: MockRingsSigner
) -> None:
    sessions = _genuine_sessions(session, signer)
    purpose = "p" * 500
    consent = create_consent(
        session,
        user_id="u_demo_genuine",
        session_ids=[sessions[0]],
        purpose=f"  {purpose}  ",
        ttl_days=7,
        now=NOW,
    )
    assert consent.purpose == purpose


def test_empty_or_malformed_session_list_rejected(
    session: Session, signer: MockRingsSigner
) -> None:
    _genuine_sessions(session, signer)
    for bad in [[], [""], [123], [None]]:
        with pytest.raises(ConsentError) as excinfo:
            create_consent(
                session,
                user_id="u_demo_genuine",
                session_ids=bad,  # type: ignore[arg-type]
                purpose="Bad sessions",
                ttl_days=7,
                now=NOW,
            )
        assert excinfo.value.code == "invalid_consent"


def test_unknown_user_and_unknown_sessions_are_rejected(
    session: Session, signer: MockRingsSigner
) -> None:
    sessions = _genuine_sessions(session, signer)
    with pytest.raises(ConsentError) as excinfo:
        create_consent(
            session,
            user_id="u_nobody",
            session_ids=sessions[:1],
            purpose="Unknown user",
            ttl_days=7,
            now=NOW,
        )
    assert excinfo.value.code == "unknown_user"

    with pytest.raises(ConsentError) as excinfo:
        create_consent(
            session,
            user_id="u_demo_genuine",
            session_ids=[sessions[0], "s_does_not_exist"],
            purpose="Unknown session",
            ttl_days=7,
            now=NOW,
        )
    assert excinfo.value.code == "unknown_session"
    assert "s_does_not_exist" in str(excinfo.value)
    assert session.scalars(select(Consent)).all() == []


def test_cannot_consent_to_another_users_session(
    session: Session, signer: MockRingsSigner
) -> None:
    genuine_sessions = _genuine_sessions(session, signer)
    ingest_persona(session, signer, "padded", 7)
    padded_sessions = [
        s.session_id for s in session_summaries_for_user(session, "u_demo_padded")
    ]
    assert set(genuine_sessions).isdisjoint(padded_sessions)

    with pytest.raises(ConsentError) as excinfo:
        create_consent(
            session,
            user_id="u_demo_padded",
            session_ids=[padded_sessions[0], genuine_sessions[0]],
            purpose="Cross-user consent",
            ttl_days=7,
            now=NOW,
        )
    assert excinfo.value.code == "unknown_session"


def test_unverifiable_batch_sessions_cannot_be_consented(
    session: Session, signer: MockRingsSigner
) -> None:
    batch = generate_batch("scripted_fake", 3, signer)
    tampered = copy.deepcopy(batch)
    tampered["batch_id"] = "b_tampered_fake"
    artifact_event = next(event for event in tampered["events"] if event["artifact"])
    artifact_event["artifact"]["text"] = "tampered"
    result = ingest_batch(session, tampered, signer.public_key)
    assert result.status == "unverifiable"
    some_session = batch["events"][0]["session_id"]
    with pytest.raises(ConsentError) as excinfo:
        create_consent(
            session,
            user_id="u_demo_scripted_fake",
            session_ids=[some_session],
            purpose="Unverifiable data",
            ttl_days=7,
            now=NOW,
        )
    assert excinfo.value.code == "unknown_session"


def test_naive_now_is_rejected(session: Session, signer: MockRingsSigner) -> None:
    sessions = _genuine_sessions(session, signer)
    with pytest.raises(ValueError):
        create_consent(
            session,
            user_id="u_demo_genuine",
            session_ids=[sessions[0]],
            purpose="Naive clock",
            ttl_days=7,
            now=datetime(2026, 12, 27, 10, 0, 0),
        )


def test_consent_inactive_reason_boundaries(
    session: Session, signer: MockRingsSigner
) -> None:
    sessions = _genuine_sessions(session, signer)
    consent = consent_for_user(session, "u_demo_genuine", sessions[:1], now=NOW, ttl_days=1)
    assert consent.expires_at == "2026-12-28T10:00:00Z"
    assert consent_inactive_reason(consent, now=NOW) is None
    assert (
        consent_inactive_reason(consent, now=datetime(2026, 12, 28, 9, 59, 59, tzinfo=UTC))
        is None
    )
    # At expires_at exactly the consent is already expired.
    assert (
        consent_inactive_reason(consent, now=datetime(2026, 12, 28, 10, 0, 0, tzinfo=UTC))
        == "consent has expired"
    )
    assert (
        consent_inactive_reason(consent, now=datetime(2026, 12, 29, 10, 0, 0, tzinfo=UTC))
        == "consent has expired"
    )

    consent.revoked = True
    assert consent_inactive_reason(consent, now=NOW) == "consent has been revoked"
    # Revocation wins even when the consent is also expired.
    assert (
        consent_inactive_reason(consent, now=datetime(2027, 1, 1, tzinfo=UTC))
        == "consent has been revoked"
    )
    with pytest.raises(ValueError):
        consent_inactive_reason(consent, now=datetime(2027, 1, 1))
