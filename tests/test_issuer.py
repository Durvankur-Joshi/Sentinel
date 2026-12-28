"""Issuer tests: record building, selective-disclosure digests, signing, revocation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import select
from sqlalchemy.orm import Session

from sentinel.canon import canon
from sentinel.config import HOLDER_KEY_FILE, ISSUER_KEY_FILE, Settings
from sentinel.crypto import (
    digest_of,
    kid_of,
    public_jwk,
    sha256_hex,
    verify_es256,
)
from sentinel.db import session_scope
from sentinel.features import session_summaries_for_user
from sentinel.generator.mock_signer import MockRingsSigner
from sentinel.issuer import (
    DECOY_COUNT,
    HIDEABLE_FIELDS,
    LIMITATIONS_TEXT,
    RECORD_TTL_DAYS,
    SCHEMA,
    IssuerError,
    build_record,
    build_skills,
    build_stats,
    issuer_document,
    record_metadata,
    revocations_public,
    revoke_record,
)
from sentinel.keys import load_private_key
from sentinel.models import AuditLog, LogBatch, Record, ReviewItem, User, Validation
from sentinel.review import decide_review_item, list_review_queue
from sentinel.validation import run_validation
from tests.helpers import consent_for_user, ingest_persona, validation_for_persona

T0 = datetime(2026, 12, 26, 10, 0, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=UTC)


def _keys(keys_dir: Path) -> tuple[ec.EllipticCurvePrivateKey, ec.EllipticCurvePrivateKey]:
    return (
        load_private_key(keys_dir / ISSUER_KEY_FILE),
        load_private_key(keys_dir / HOLDER_KEY_FILE),
    )


def _settings(keys_dir: Path) -> Settings:
    return Settings(_env_file=None, sentinel_keys_dir=str(keys_dir))


def _verified_validation(session: Session, signer: MockRingsSigner) -> Validation:
    validation = validation_for_persona(session, signer, "genuine", 7, consent_now=T0, now=NOW)
    assert validation.status == "verified"
    return validation


def _issue(
    session: Session,
    keys_dir: Path,
    validation: Validation,
    *,
    now: datetime = NOW,
) -> Record:
    issuer_key, holder_key = _keys(keys_dir)
    return build_record(
        session,
        validation_id=validation.id,
        issuer_key=issuer_key,
        holder_key=holder_key,
        settings=_settings(keys_dir),
        now=now,
    )


def _no_floats(value: Any) -> bool:
    if isinstance(value, float):
        return False
    if isinstance(value, dict):
        return all(isinstance(key, str) and _no_floats(item) for key, item in value.items())
    if isinstance(value, list):
        return all(_no_floats(item) for item in value)
    return True


def test_build_record_produces_spec_payload_and_signature(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> None:
    validation = _verified_validation(session, signer)
    record = _issue(session, keys_dir, validation)
    issuer_key, holder_key = _keys(keys_dir)

    assert record.id.startswith("r_") and len(record.id) == 14
    assert record.status == "valid"
    assert record.issued_at == "2026-12-27T12:00:00Z"
    payload = record.payload
    assert set(payload) == {
        "record_id",
        "schema",
        "issuer",
        "kid",
        "issued_at",
        "expires_at",
        "validation",
        "evidence_commitment",
        "cnf",
        "_sd",
    }
    assert payload["record_id"] == record.id
    assert payload["schema"] == SCHEMA == "sentinel/1"
    assert payload["issuer"] == "sentinel-demo"
    assert payload["kid"] == kid_of(issuer_key.public_key())
    assert payload["issued_at"] == record.issued_at
    assert payload["expires_at"] == (NOW + timedelta(days=RECORD_TTL_DAYS)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    assert payload["validation"] == {
        "status": "verified",
        "rules_version": validation.rules_version,
        "reviewed": False,
    }
    assert payload["cnf"] == public_jwk(holder_key.public_key())
    assert _no_floats(payload)

    # _sd = digests of the seven hideable fields plus decoys, sorted and unique.
    fields = record.salts_json["fields"]
    expected_fields = {
        "name",
        "college",
        "skills",
        "stats",
        "summary_en",
        "summary_hi|mr",
        "limitations",
    }
    assert set(fields) == set(HIDEABLE_FIELDS) == expected_fields
    field_digests = {digest_of(fields[name]) for name in HIDEABLE_FIELDS}
    sd = payload["_sd"]
    assert sd == sorted(set(sd))
    assert len(sd) == len(HIDEABLE_FIELDS) + DECOY_COUNT == 11
    assert field_digests.issubset(set(sd))
    assert len(field_digests & set(sd)) == 7

    # Salted triples carry the real values but never the signed payload itself.
    user = session.get(User, "u_demo_genuine")
    assert user is not None and user.holder_jwk == payload["cnf"]
    assert fields["name"][1:] == ["name", user.display_name]
    assert fields["college"][1:] == ["college", user.college]
    assert fields["limitations"][1:] == ["limitations", LIMITATIONS_TEXT]
    assert isinstance(fields["stats"][2]["sessions"], int)
    assert isinstance(fields["summary_en"][2], str) and fields["summary_en"][2]
    assert set(fields["summary_hi|mr"][2]) == {"hi", "mr"}
    assert all(isinstance(text, str) and text for text in fields["summary_hi|mr"][2].values())
    assert all(len(fields[name]) == 3 and isinstance(fields[name][0], str) for name in fields)
    assert "Smita" not in str(canon(payload))

    # Issuer signature and record hash.
    assert verify_es256(
        issuer_key.public_key(), canon(payload), record.signature
    )
    assert record.record_hash == sha256_hex(
        canon({"payload": payload, "signature": record.signature})
    )

    # Evidence commitment = sorted chain tips of the consented batches.
    summaries = session_summaries_for_user(session, "u_demo_genuine")
    batch_ids = {summary.batch_id for summary in summaries}
    batches = session.scalars(select(LogBatch).where(LogBatch.id.in_(batch_ids))).all()
    tips = sorted({batch.chain_tip for batch in batches})
    assert len(tips) >= 1
    assert payload["evidence_commitment"] == tips

    audits = session.scalars(
        select(AuditLog).where(AuditLog.action == "record.issued")
    ).all()
    assert len(audits) == 1
    assert audits[0].actor == "issuer"
    assert audits[0].ref == record.id
    assert audits[0].detail["record_hash"] == record.record_hash


def test_build_record_refuses_unverified_validations(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> None:
    needing_review = validation_for_persona(
        session, signer, "padded", 7, consent_now=T0, now=NOW
    )
    flagged = validation_for_persona(
        session, signer, "scripted_fake", 7, consent_now=T0, now=NOW
    )
    assert needing_review.status == "needs_review"
    assert flagged.status == "flagged"

    for validation in (needing_review, flagged):
        with pytest.raises(IssuerError) as excinfo:
            _issue(session, keys_dir, validation)
        assert excinfo.value.code == "not_verified"
    assert session.scalars(select(Record)).all() == []

    with pytest.raises(IssuerError) as excinfo:
        issuer_key, holder_key = _keys(keys_dir)
        build_record(
            session,
            validation_id="v_missing",
            issuer_key=issuer_key,
            holder_key=holder_key,
            settings=_settings(keys_dir),
            now=NOW,
        )
    assert excinfo.value.code == "validation_not_found"


def test_approved_review_can_be_issued_with_reviewed_flag(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> None:
    validation = validation_for_persona(session, signer, "padded", 7, consent_now=T0, now=NOW)
    items = list_review_queue(session, now=NOW)
    assert len(items) == 1
    decide_review_item(session, items[0].item_id, decision="approve", note="ok", now=NOW)
    record = _issue(session, keys_dir, validation)
    assert record.payload["validation"] == {
        "status": "verified",
        "rules_version": validation.rules_version,
        "reviewed": True,
    }


def test_record_tampering_fails_issuer_signature(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> None:
    validation = _verified_validation(session, signer)
    record = _issue(session, keys_dir, validation)
    issuer_key, holder_key = _keys(keys_dir)
    payload = dict(record.payload)

    edited = dict(payload)
    edited["issuer"] = "someone-else"
    assert not verify_es256(issuer_key.public_key(), canon(edited), record.signature)

    changed_expiry = dict(payload)
    changed_expiry["expires_at"] = "2030-01-01T00:00:00Z"
    assert not verify_es256(issuer_key.public_key(), canon(changed_expiry), record.signature)

    assert not verify_es256(
        issuer_key.public_key(), canon(payload), record.signature[:-2] + "AA"
    )
    assert not verify_es256(
        holder_key.public_key(), canon(payload), record.signature
    )


def test_revoke_record_and_public_list(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> None:
    first = _issue(session, keys_dir, _verified_validation(session, signer))
    second_validation = validation_for_persona(
        session, signer, "genuine", 8, consent_now=T0, now=NOW
    )
    second = _issue(session, keys_dir, second_validation)

    revocation = revoke_record(
        session, second.id, reason="  shared by mistake  ", now=NOW
    )
    assert revocation.record_id == second.id
    assert revocation.reason == "shared by mistake"
    assert revocation.revoked_at == "2026-12-27T12:00:00Z"
    assert revocation.revoke_tx is None
    assert session.get(Record, second.id).status == "revoked"
    assert session.get(Record, first.id).status == "valid"

    with pytest.raises(IssuerError) as excinfo:
        revoke_record(session, second.id, reason="again", now=NOW)
    assert excinfo.value.code == "already_revoked"
    with pytest.raises(IssuerError) as excinfo:
        revoke_record(session, "r_missing", reason="x", now=NOW)
    assert excinfo.value.code == "record_not_found"
    with pytest.raises(IssuerError) as excinfo:
        revoke_record(session, first.id, reason="   ", now=NOW)
    assert excinfo.value.code == "reason_required"
    with pytest.raises(IssuerError) as excinfo:
        revoke_record(session, first.id, reason="ok", revoke_tx="  ", now=NOW)
    assert excinfo.value.code == "invalid_revoke_tx"

    with_tx = revoke_record(
        session,
        first.id,
        reason="lost key",
        revoke_tx="0xabc123",
        now=NOW + timedelta(minutes=1),
    )
    assert with_tx.revoke_tx == "0xabc123"

    public = revocations_public(session)
    assert [row["record_id"] for row in public] == [second.id, first.id]
    assert public[1] == {
        "record_id": first.id,
        "revoked_at": "2026-12-27T12:01:00Z",
        "reason": "lost key",
        "revoke_tx": "0xabc123",
    }
    actions = [
        row.action
        for row in session.scalars(
            select(AuditLog).where(AuditLog.action == "record.revoked")
        ).all()
    ]
    assert actions == ["record.revoked", "record.revoked"]


def test_issuer_document_and_record_metadata_hide_salts(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> None:
    issuer_key, _holder_key = _keys(keys_dir)
    document = issuer_document(issuer_key, _settings(keys_dir))
    assert document == {
        "issuer": "sentinel-demo",
        "keys": [
            {
                "kid": kid_of(issuer_key.public_key()),
                "jwk": public_jwk(issuer_key.public_key()),
            }
        ],
    }

    record = _issue(session, keys_dir, _verified_validation(session, signer))
    metadata = record_metadata(record)
    assert set(metadata) == {
        "record_id",
        "validation_id",
        "status",
        "issued_at",
        "expires_at",
        "record_hash",
        "hideable_fields",
        "anchor",
    }
    assert metadata["hideable_fields"] == sorted(HIDEABLE_FIELDS)
    assert metadata["anchor"] == {
        "tx": None,
        "chain_id": None,
        "block": None,
        "anchored_at": None,
    }
    assert "salts_json" not in metadata
    assert record.salts_json["fields"]["name"][0] not in str(metadata)
    assert record.signature not in str(metadata)


def test_build_skills_and_stats_are_integer_only() -> None:
    sessions = [
        {
            "completed": 2,
            "success": 1,
            "events_count": 3,
            "work_s": 5400,
            "artifacts": 2,
            "events": [
                {
                    "completed": True,
                    "success": True,
                    "difficulty": 3,
                    "skill_tags": ["python", "debugging"],
                },
                {
                    "completed": True,
                    "success": False,
                    "difficulty": 5,
                    "skill_tags": ["python"],
                },
                {
                    "completed": False,
                    "success": True,
                    "difficulty": 4,
                    "skill_tags": ["ignored"],
                },
            ],
        },
        {
            "completed": 1,
            "success": 1,
            "events_count": 1,
            "work_s": 1800,
            "artifacts": 1,
            "events": [
                {
                    "completed": True,
                    "success": True,
                    "difficulty": 5,
                    "skill_tags": ["python"],
                }
            ],
        },
    ]
    skills = build_skills(sessions)
    assert skills == [
        {"tag": "debugging", "level": 3, "events": 1, "success_bp": 10000},
        {"tag": "python", "level": 5, "events": 3, "success_bp": 6666},
    ]
    assert build_stats(sessions) == {
        "sessions": 2,
        "events": 4,
        "completed": 3,
        "success_bp": 6666,
        "work_hours": 2,
        "artifacts": 3,
    }
    # A tag with only failed events is listed with level 0.
    zero = build_skills(
        [
            {
                "completed": 1,
                "success": 0,
                "events_count": 1,
                "work_s": 60,
                "artifacts": 0,
                "events": [
                    {
                        "completed": True,
                        "success": False,
                        "difficulty": 2,
                        "skill_tags": ["css"],
                    }
                ],
            }
        ]
    )
    assert zero == [{"tag": "css", "level": 0, "events": 1, "success_bp": 0}]
    assert build_stats([])["success_bp"] == 0


def test_issue_requires_nothing_else_committed(
    session_factory: Any, signer: MockRingsSigner, keys_dir: Path
) -> None:
    # Sanity: an approved pending item persists as verified for a later session.
    with session_scope(session_factory) as db:
        batch = ingest_persona(db, signer, "padded", 7)
        session_ids = [
            summary.session_id
            for summary in session_summaries_for_user(db, "u_demo_padded")
            if summary.batch_id == batch["batch_id"]
        ]
        consent = consent_for_user(db, "u_demo_padded", session_ids)
        validation = run_validation(db, consent.id, now=NOW)
        item = db.scalar(select(ReviewItem).where(ReviewItem.validation_id == validation.id))
        assert item is not None
        decide_review_item(db, item.id, decision="approve", note="ok", now=NOW)
        record = build_record(
            db,
            validation_id=validation.id,
            issuer_key=load_private_key(keys_dir / ISSUER_KEY_FILE),
            holder_key=load_private_key(keys_dir / HOLDER_KEY_FILE),
            settings=_settings(keys_dir),
            now=NOW,
        )
        record_id = record.id
    with session_scope(session_factory) as db:
        stored = db.get(Record, record_id)
        assert stored is not None
        assert stored.payload["validation"]["reviewed"] is True
