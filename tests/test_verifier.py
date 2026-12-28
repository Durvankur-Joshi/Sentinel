"""Python verifier mirror tests: every spec 9.5 failure mode (steps 1-5)."""

from __future__ import annotations

import copy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy.orm import Session

from sentinel.canon import canon
from sentinel.config import HOLDER_KEY_FILE, ISSUER_KEY_FILE, Settings
from sentinel.crypto import sign_es256
from sentinel.generator.mock_signer import MockRingsSigner
from sentinel.issuer import build_record, issuer_document, revoke_record
from sentinel.keys import generate_private_key, load_private_key
from sentinel.models import Record
from sentinel.presenter import create_presentation
from sentinel.verifier import verify_presentation
from tests.helpers import validation_for_persona

T0 = datetime(2026, 12, 26, 10, 0, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=UTC)
STEP_ORDER = [
    "issuer_key",
    "issuer_signature",
    "record_expiry",
    "revocation",
    "disclosures",
    "holder_binding",
]


def _keys(keys_dir: Path) -> tuple[ec.EllipticCurvePrivateKey, ec.EllipticCurvePrivateKey]:
    return (
        load_private_key(keys_dir / ISSUER_KEY_FILE),
        load_private_key(keys_dir / HOLDER_KEY_FILE),
    )


def _setup(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> tuple[Record, dict[str, Any], dict[str, dict[str, Any]]]:
    validation = validation_for_persona(session, signer, "genuine", 7, consent_now=T0, now=NOW)
    issuer_key, holder_key = _keys(keys_dir)
    settings = Settings(_env_file=None, sentinel_keys_dir=str(keys_dir))
    record = build_record(
        session,
        validation_id=validation.id,
        issuer_key=issuer_key,
        holder_key=holder_key,
        settings=settings,
        now=NOW,
    )
    presentation = create_presentation(
        session,
        record_id=record.id,
        fields=["name", "skills"],
        audience="employer:acme-demo",
        ttl_minutes=120,
        holder_key=holder_key,
        now=NOW,
    )
    document = issuer_document(issuer_key, settings)
    issuer_keys = {entry["kid"]: entry["jwk"] for entry in document["keys"]}
    return record, copy.deepcopy(presentation.body), issuer_keys


def _step(report: Any, name: str) -> Any:
    return next(step for step in report.steps if step.name == name)


def test_valid_presentation_passes_all_steps(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> None:
    record, body, issuer_keys = _setup(session, signer, keys_dir)
    report = verify_presentation(body, issuer_keys=issuer_keys, now=NOW)
    assert report.valid is True
    assert [step.name for step in report.steps] == STEP_ORDER
    assert all(step.ok for step in report.steps)
    assert report.record_id == record.id
    assert report.audience == "employer:acme-demo"
    assert set(report.revealed) == {"name", "skills"}
    assert report.revealed["name"] == record.salts_json["fields"]["name"][2]
    assert report.hidden_digest_count == len(record.payload["_sd"]) - 2 == 9
    assert "does not prove skill or authorship" in report.note
    kid = body["record"]["payload"]["kid"]
    assert _step(report, "issuer_key").detail == f"issuer key '{kid}' found"
    assert _step(report, "holder_binding").detail == (
        "created by the holder for 'employer:acme-demo', inside its time window"
    )
    # Exact window boundaries are inclusive.
    binding = body["binding"]
    assert verify_presentation(
        body,
        issuer_keys=issuer_keys,
        now=datetime.fromtimestamp(binding["iat"], UTC),
    ).valid
    assert verify_presentation(
        body,
        issuer_keys=issuer_keys,
        now=datetime.fromtimestamp(binding["exp"], UTC),
    ).valid


def test_malformed_bodies_fail_shape(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> None:
    _record, body, issuer_keys = _setup(session, signer, keys_dir)
    cases: list[dict[str, Any]] = [
        {},
        {"record": "nope"},
        {"record": {"payload": {}, "signature": 5}, "disclosures": [], "binding": {}},
        {"record": body["record"], "disclosures": "nope", "binding": body["binding"]},
        {"record": body["record"], "disclosures": body["disclosures"], "binding": []},
    ]
    for broken in cases:
        report = verify_presentation(broken, issuer_keys=issuer_keys, now=NOW)
        assert report.valid is False
        assert report.steps == [
            report.steps[0].model_copy(
                update={"name": "shape", "ok": False, "detail": "presentation is malformed"}
            )
        ]
        assert report.note == "This is not a well-formed presentation."


def test_unknown_kid_and_edited_payload_fail_signature_checks(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> None:
    _record, body, issuer_keys = _setup(session, signer, keys_dir)

    edited = copy.deepcopy(body)
    edited["record"]["payload"]["issuer"] = "evil-issuer"
    report = verify_presentation(edited, issuer_keys=issuer_keys, now=NOW)
    assert report.valid is False
    assert _step(report, "issuer_signature").ok is False
    assert _step(report, "issuer_signature").detail == (
        "Record has been edited or is not from this issuer"
    )
    assert report.note == "At least one check failed; do not trust this presentation."

    bad_sig = copy.deepcopy(body)
    bad_sig["record"]["signature"] = sign_es256(
        generate_private_key(), canon(bad_sig["record"]["payload"])
    )
    report = verify_presentation(bad_sig, issuer_keys=issuer_keys, now=NOW)
    assert _step(report, "issuer_signature").ok is False

    unknown = copy.deepcopy(body)
    unknown["record"]["payload"]["kid"] = "0000000000000000"
    report = verify_presentation(unknown, issuer_keys=issuer_keys, now=NOW)
    assert _step(report, "issuer_key").ok is False
    assert _step(report, "issuer_key").detail == "Unknown issuer"
    assert _step(report, "issuer_signature").ok is False

    report = verify_presentation(body, issuer_keys={}, now=NOW)
    assert report.valid is False
    assert _step(report, "issuer_key").ok is False


def test_expiry_and_revocation_failures(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> None:
    record, body, issuer_keys = _setup(session, signer, keys_dir)

    # Presentation window expired.
    late = datetime.fromtimestamp(body["binding"]["exp"] + 1, UTC)
    report = verify_presentation(body, issuer_keys=issuer_keys, now=late)
    assert report.valid is False
    assert _step(report, "holder_binding").ok is False
    assert _step(report, "holder_binding").detail == "presentation is outside its time window"

    # Before the presentation was created.
    early = datetime.fromtimestamp(body["binding"]["iat"] - 1, UTC)
    report = verify_presentation(body, issuer_keys=issuer_keys, now=early)
    assert _step(report, "holder_binding").ok is False

    # Record expiry (record lives 90 days; presentation window is 2 hours).
    expired_at = datetime(
        int(record.payload["expires_at"][0:4]),
        int(record.payload["expires_at"][5:7]),
        int(record.payload["expires_at"][8:10]),
        int(record.payload["expires_at"][11:13]),
        int(record.payload["expires_at"][14:16]),
        int(record.payload["expires_at"][17:19]),
        tzinfo=UTC,
    ) + timedelta(seconds=1)
    fresh_binding = copy.deepcopy(body)
    fresh_binding_holder = _keys(keys_dir)[1]
    from sentinel.presenter import digest_of_disclosures, sign_binding

    binding = fresh_binding["binding"]
    binding["iat"] = int(expired_at.timestamp()) - 10
    binding["exp"] = int(expired_at.timestamp()) + 10
    binding["sig"] = sign_binding(
        fresh_binding_holder,
        binding["aud"],
        binding["nonce"],
        binding["iat"],
        binding["exp"],
        binding["record_id"],
        digest_of_disclosures(fresh_binding["disclosures"]),
    )
    report = verify_presentation(fresh_binding, issuer_keys=issuer_keys, now=expired_at)
    assert report.valid is False
    assert _step(report, "record_expiry").ok is False
    assert _step(report, "record_expiry").detail == "record has expired"

    # Off-chain revocation list.
    report = verify_presentation(
        body, issuer_keys=issuer_keys, now=NOW, revoked_record_ids={record.id}
    )
    assert report.valid is False
    assert _step(report, "revocation").ok is False
    assert _step(report, "revocation").detail == "record has been revoked"

    revoke_record(session, record.id, reason="lost", now=NOW)
    assert verify_presentation(body, issuer_keys=issuer_keys, now=NOW).valid is True


def test_disclosure_and_binding_tampering_fails(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> None:
    _record, body, issuer_keys = _setup(session, signer, keys_dir)

    # Swapped revealed value.
    swapped = copy.deepcopy(body)
    swapped["disclosures"][0][2] = "Someone Else"
    report = verify_presentation(swapped, issuer_keys=issuer_keys, now=NOW)
    assert report.valid is False
    assert _step(report, "disclosures").ok is False
    assert _step(report, "disclosures").detail == (
        "Revealed value does not match the record: name"
    )
    assert _step(report, "holder_binding").ok is False
    assert _step(report, "holder_binding").detail == (
        "disclosure digest hash does not match the disclosures"
    )

    # Swapped salt for a real value.
    salt_swapped = copy.deepcopy(body)
    salt_swapped["disclosures"][0][0] = "AAAAAAAAAAAAAAAAAAAAAA"
    report = verify_presentation(salt_swapped, issuer_keys=issuer_keys, now=NOW)
    assert _step(report, "disclosures").ok is False

    # Removing a disclosure changes the sdh, so binding fails (and split/errors).
    dropped = copy.deepcopy(body)
    dropped["disclosures"] = dropped["disclosures"][:1]
    report = verify_presentation(dropped, issuer_keys=issuer_keys, now=NOW)
    assert _step(report, "disclosures").ok is True
    assert _step(report, "holder_binding").ok is False
    assert _step(report, "holder_binding").detail == (
        "disclosure digest hash does not match the disclosures"
    )

    # Binding names a different record.
    wrong_record = copy.deepcopy(body)
    wrong_record["binding"]["record_id"] = "r_someoneelse"
    report = verify_presentation(wrong_record, issuer_keys=issuer_keys, now=NOW)
    assert _step(report, "holder_binding").detail == "binding names a different record"

    # Holder signature tampered.
    bad_sig = copy.deepcopy(body)
    bad_sig["binding"]["sig"] = sign_es256(generate_private_key(), b"hello")
    report = verify_presentation(bad_sig, issuer_keys=issuer_keys, now=NOW)
    assert _step(report, "holder_binding").detail == (
        "holder signature does not match this binding"
    )

    # Binding pointed at another holder key fails the cnf check.
    other_key = generate_private_key()
    from sentinel.crypto import public_jwk

    wrong_cnf = copy.deepcopy(body)
    wrong_cnf["record"]["payload"]["cnf"] = public_jwk(other_key.public_key())
    report = verify_presentation(wrong_cnf, issuer_keys=issuer_keys, now=NOW)
    # Payload edit invalidates the issuer signature too.
    assert _step(report, "issuer_signature").ok is False
    assert _step(report, "holder_binding").ok is False


def test_presentation_with_no_disclosures_still_verifies(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> None:
    record, _body, issuer_keys = _setup(session, signer, keys_dir)
    holder_key = _keys(keys_dir)[1]
    empty = create_presentation(
        session,
        record_id=record.id,
        fields=["limitations"],
        audience="employer:x",
        ttl_minutes=5,
        holder_key=holder_key,
        now=NOW,
    )
    body = copy.deepcopy(empty.body)
    # Rebind with zero disclosures to prove selective reveal can hide everything.
    from sentinel.presenter import digest_of_disclosures, sign_binding

    binding = body["binding"]
    binding["sdh"] = digest_of_disclosures([])
    binding["sig"] = sign_binding(
        holder_key,
        binding["aud"],
        binding["nonce"],
        binding["iat"],
        binding["exp"],
        binding["record_id"],
        binding["sdh"],
    )
    body["disclosures"] = []
    report = verify_presentation(body, issuer_keys=issuer_keys, now=NOW)
    assert report.valid is True
    assert report.revealed == {}
    assert report.hidden_digest_count == 11


def test_now_must_be_timezone_aware(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> None:
    _record, body, issuer_keys = _setup(session, signer, keys_dir)
    with pytest.raises(ValueError, match="timezone-aware"):
        verify_presentation(
            body,
            issuer_keys=issuer_keys,
            now=datetime(2026, 12, 27, 12, 0, 0),
        )
