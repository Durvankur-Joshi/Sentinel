"""Presenter tests: holder-bound presentations, selective disclosure, expiry/revocation."""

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
from sentinel.crypto import b64u, digest_of, public_jwk, sha256, verify_es256
from sentinel.features import parse_ts
from sentinel.generator.mock_signer import MockRingsSigner
from sentinel.issuer import build_record
from sentinel.keys import load_private_key
from sentinel.models import AuditLog, Presentation, Record
from sentinel.presenter import (
    MAX_AUDIENCE_CHARS,
    MAX_TTL_MINUTES,
    MIN_TTL_MINUTES,
    PresenterError,
    binding_message,
    create_presentation,
    digest_of_disclosures,
    sign_binding,
)
from tests.helpers import validation_for_persona

T0 = datetime(2026, 12, 26, 10, 0, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=UTC)


def _keys(keys_dir: Path) -> tuple[ec.EllipticCurvePrivateKey, ec.EllipticCurvePrivateKey]:
    return (
        load_private_key(keys_dir / ISSUER_KEY_FILE),
        load_private_key(keys_dir / HOLDER_KEY_FILE),
    )


def _make_record(session: Session, signer: MockRingsSigner, keys_dir: Path) -> Record:
    validation = validation_for_persona(session, signer, "genuine", 7, consent_now=T0, now=NOW)
    issuer_key, holder_key = _keys(keys_dir)
    return build_record(
        session,
        validation_id=validation.id,
        issuer_key=issuer_key,
        holder_key=holder_key,
        settings=Settings(_env_file=None, sentinel_keys_dir=str(keys_dir)),
        now=NOW,
    )


def _present(
    session: Session,
    keys_dir: Path,
    record_id: str,
    *,
    fields: list[str] | None = None,
    audience: str = "employer:acme-demo",
    ttl_minutes: int = 120,
    now: datetime = NOW,
) -> Presentation:
    _issuer_key, holder_key = _keys(keys_dir)
    return create_presentation(
        session,
        record_id=record_id,
        fields=fields if fields is not None else ["name", "skills"],
        audience=audience,
        ttl_minutes=ttl_minutes,
        holder_key=holder_key,
        now=now,
    )


def test_presentation_shape_selective_disclosure_and_binding_signature(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> None:
    record = _make_record(session, signer, keys_dir)
    _issuer_key, holder_key = _keys(keys_dir)
    presentation = _present(session, keys_dir, record.id, fields=["skills", "name"])

    assert presentation.id.startswith("p_") and len(presentation.id) == 14
    assert presentation.record_id == record.id
    assert presentation.audience == "employer:acme-demo"
    assert presentation.created_at == "2026-12-27T12:00:00Z"
    assert presentation.expires_at == "2026-12-27T14:00:00Z"
    body = presentation.body
    assert set(body) == {"record", "disclosures", "binding"}
    assert body["record"] == {"payload": record.payload, "signature": record.signature}

    disclosures = body["disclosures"]
    assert [item[1] for item in disclosures] == ["name", "skills"]  # sorted by field
    fields = record.salts_json["fields"]
    assert disclosures == [fields["name"], fields["skills"]]
    # Hidden fields never appear in the presentation body.
    serialized = canon(body)
    for hidden in ("college", "stats", "summary_en", "summary_hi|mr", "limitations"):
        assert fields[hidden][0].encode() not in serialized
        assert canon(fields[hidden]) not in serialized
        if isinstance(fields[hidden][2], str):
            assert fields[hidden][2].encode() not in serialized

    binding = body["binding"]
    assert set(binding) == {"aud", "nonce", "iat", "exp", "record_id", "sdh", "sig"}
    assert binding["aud"] == "employer:acme-demo"
    assert binding["record_id"] == record.id
    assert binding["iat"] == int(NOW.timestamp())
    assert binding["exp"] == binding["iat"] + 120 * 60
    assert len(binding["nonce"]) == 22  # 16 random bytes base64url
    assert binding["sdh"] == digest_of_disclosures(disclosures)
    assert binding["sdh"] == b64u(sha256(canon(disclosures)))
    assert binding["sdh"] != digest_of_disclosures(list(reversed(disclosures)))

    # Holder signature over canon({aud, nonce, iat, exp, record_id, sdh}).
    expected_message = canon(
        {
            "aud": binding["aud"],
            "nonce": binding["nonce"],
            "iat": binding["iat"],
            "exp": binding["exp"],
            "record_id": binding["record_id"],
            "sdh": binding["sdh"],
        }
    )
    assert binding_message(
        binding["aud"],
        binding["nonce"],
        binding["iat"],
        binding["exp"],
        binding["record_id"],
        binding["sdh"],
    ) == expected_message
    assert verify_es256(holder_key.public_key(), expected_message, binding["sig"])
    # ECDSA is randomized; the helper signs the same message, so it verifies too.
    assert verify_es256(
        holder_key.public_key(),
        expected_message,
        sign_binding(
            holder_key,
            binding["aud"],
            binding["nonce"],
            binding["iat"],
            binding["exp"],
            binding["record_id"],
            binding["sdh"],
        ),
    )
    assert public_jwk(holder_key.public_key()) == record.payload["cnf"]

    # Every revealed digest is in the signed _sd; the decoys remain.
    for disclosure in disclosures:
        assert digest_of(disclosure) in record.payload["_sd"]

    audit = session.scalar(
        select(AuditLog).where(AuditLog.action == "presentation.created")
    )
    assert audit is not None
    assert audit.actor == "holder"
    assert audit.ref == presentation.id
    assert audit.detail == {
        "record_id": record.id,
        "fields": ["name", "skills"],
        "audience": "employer:acme-demo",
        "expires_at": "2026-12-27T14:00:00Z",
    }


def test_presentations_are_unique_per_call_and_audience_trimmed(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> None:
    record = _make_record(session, signer, keys_dir)
    first = _present(session, keys_dir, record.id, audience="  employer:a  ", fields=["stats"])
    second = _present(session, keys_dir, record.id, audience="employer:a", fields=["stats"])
    assert first.id != second.id
    assert first.audience == "employer:a"
    assert first.body["binding"]["nonce"] != second.body["binding"]["nonce"]
    assert first.body["binding"]["sig"] != second.body["binding"]["sig"]
    assert first.expires_at == parse_ts("2026-12-27T14:00:00Z").strftime("%Y-%m-%dT%H:%M:%SZ")


def test_presentation_rejects_bad_fields_audience_ttl_and_record_state(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> None:
    record = _make_record(session, signer, keys_dir)

    def expect(code: str, **kwargs: Any) -> None:
        with pytest.raises(PresenterError) as excinfo:
            _present(session, keys_dir, kwargs.pop("record_id", record.id), **kwargs)
        assert excinfo.value.code == code
        assert str(excinfo.value)

    expect("unknown_field", fields=["name", "secret"])
    expect("unknown_field", fields=[])
    expect("unknown_field", fields=[""])
    expect("invalid_audience", audience="   ")
    expect("invalid_audience", audience="x" * (MAX_AUDIENCE_CHARS + 1))
    expect("invalid_ttl", ttl_minutes=MIN_TTL_MINUTES - 1)
    expect("invalid_ttl", ttl_minutes=MAX_TTL_MINUTES + 1)
    expect("invalid_ttl", ttl_minutes=True)
    expect("record_not_found", record_id="r_missing")

    # Boundary values still work.
    assert _present(
        session, keys_dir, record.id, fields=["name"], ttl_minutes=MIN_TTL_MINUTES
    ).body["binding"]["exp"] == int(NOW.timestamp()) + 60
    assert _present(
        session, keys_dir, record.id, fields=["name"], ttl_minutes=MAX_TTL_MINUTES
    ).body["binding"]["exp"] == int(NOW.timestamp()) + MAX_TTL_MINUTES * 60

    # Expired record.
    _issuer_key, holder_key = _keys(keys_dir)
    with pytest.raises(PresenterError) as excinfo:
        create_presentation(
            session,
            record_id=record.id,
            fields=["name"],
            audience="employer:a",
            ttl_minutes=10,
            holder_key=holder_key,
            now=parse_ts(record.payload["expires_at"]) + timedelta(seconds=1),
        )
    assert excinfo.value.code == "record_expired"


def test_revoked_record_cannot_be_presented(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> None:
    from sentinel.issuer import revoke_record

    record = _make_record(session, signer, keys_dir)
    revoke_record(session, record.id, reason="no longer sharing", now=NOW)
    with pytest.raises(PresenterError) as excinfo:
        _present(session, keys_dir, record.id)
    assert excinfo.value.code == "record_revoked"


def test_binding_signature_covers_every_binding_field(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> None:
    record = _make_record(session, signer, keys_dir)
    presentation = _present(session, keys_dir, record.id)
    binding = presentation.body["binding"]
    _issuer_key, holder_key = _keys(keys_dir)
    base = {
        "aud": binding["aud"],
        "nonce": binding["nonce"],
        "iat": binding["iat"],
        "exp": binding["exp"],
        "record_id": binding["record_id"],
        "sdh": binding["sdh"],
    }
    for key in base:
        changed = dict(base)
        changed[key] = (
            changed[key] + 1 if isinstance(changed[key], int) else str(changed[key]) + "x"
        )
        assert not verify_es256(holder_key.public_key(), canon(changed), binding["sig"])
