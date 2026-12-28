"""Record builder and issuer (spec sections 7.2, 8.2 and 10).

A record is issued only from a validation whose effective status is
`verified` (a human approval in the review console also ends there), so a
`needs_review` or `flagged` case can never become a signed record. The
issuer key signs the visible payload; hideable fields never enter the
payload itself — only salted digests do (plus decoys), so the verifier can
confirm a revealed value without ever seeing the hidden ones.

Everything in the signed payload is integers and strings only (no floats),
canonicalised with `canon` before signing so Python and the browser agree
byte for byte. Only `record_hash` (32-byte SHA-256, hex) is ever shown to
the chain layer (D4).
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import select
from sqlalchemy.orm import Session

from sentinel.canon import canon
from sentinel.config import Settings
from sentinel.crypto import (
    digest_of,
    kid_of,
    make_disclosure,
    public_jwk,
    sha256_hex,
    sign_es256,
)
from sentinel.db import utc_now_iso, write_audit
from sentinel.models import Consent, LogBatch, Record, Revocation, User, Validation
from sentinel.summary import (
    LIMITATIONS_TEXT,
    SUMMARY_FIELDS,
    build_fact_sheet,
    generate_summaries,
    summary_disclosure_values,
)
from sentinel.validation import events_for_consent

SCHEMA = "sentinel/1"
RECORD_TTL_DAYS = 90  # [ASSUMPTION] the spec gives no record lifetime; 90 days
MIN_DECOYS = 3
MAX_DECOYS = 5
DECOY_COUNT = 4  # inside the spec's 3-to-5 window
HIDEABLE_FIELDS = (
    "name",
    "college",
    "skills",
    "stats",
    *SUMMARY_FIELDS,
    "limitations",
)
STATUSES_ISSUABLE = ("verified",)

# Fixed "does not prove" text from spec 6.5 lives in `sentinel.summary`;
# every record carries the same EN words in the signed field so nobody can
# quietly soften them. Localized fixed texts are served by the summary API.


class IssuerError(ValueError):
    """Record could not be issued or revoked; `code` is the stable API error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _clock(now: datetime | None) -> datetime:
    current = now if now is not None else datetime.now(UTC)
    if current.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    return current


def build_skills(sessions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One entry per claimed skill tag, over completed work events only.

    [ASSUMPTION] "level" is the highest difficulty among *successful*
    completed events carrying the tag (0 when the tag has no wins); the
    spec's `skills[{tag, level, events, success_bp}]` does not define level.
    """
    completed: list[dict[str, Any]] = [
        event for session in sessions for event in session["events"] if event["completed"]
    ]
    tags = sorted({tag for event in completed for tag in event["skill_tags"]})
    skills: list[dict[str, Any]] = []
    for tag in tags:
        tagged = [event for event in completed if tag in event["skill_tags"]]
        wins = [event for event in tagged if event["success"]]
        level = max((event["difficulty"] for event in wins), default=0)
        successes = len(wins)
        skills.append(
            {
                "tag": tag,
                "level": level,
                "events": len(tagged),
                "success_bp": (successes * 10000) // len(tagged),
            }
        )
    return skills


def build_stats(sessions: list[dict[str, Any]]) -> dict[str, int]:
    """Whole-record integer stats over the consented sessions."""
    completed = sum(session["completed"] for session in sessions)
    success = sum(session["success"] for session in sessions)
    work_s = sum(session["work_s"] for session in sessions)
    artifacts = sum(session["artifacts"] for session in sessions)
    return {
        "sessions": len(sessions),
        "events": sum(session["events_count"] for session in sessions),
        "completed": completed,
        "success_bp": (success * 10000) // completed if completed else 0,
        "work_hours": work_s // 3600,
        "artifacts": artifacts,
    }


def _evidence_commitment(db: Session, consent: Consent) -> list[str]:
    """Sorted chain tips of the verified batches behind the consented sessions."""
    events = events_for_consent(db, consent)
    batch_ids = sorted({event.batch_id for event in events})
    tips = db.scalars(
        select(LogBatch.chain_tip).where(LogBatch.id.in_(batch_ids))
    ).all()
    return sorted(tips)


def _build_disclosures(facts: dict[str, Any]) -> tuple[dict[str, list[Any]], list[str]]:
    """A salted disclosure triple per hideable field, plus their digests."""
    fields: dict[str, list[Any]] = {
        name: make_disclosure(name, facts[name]) for name in HIDEABLE_FIELDS
    }
    digests = [digest_of(fields[name]) for name in HIDEABLE_FIELDS]
    seen = set(digests)
    while len(seen) < len(HIDEABLE_FIELDS) + DECOY_COUNT:
        decoy = digest_of(make_disclosure("decoy", secrets.token_hex(8)))
        seen.add(decoy)
    return fields, sorted(seen)


def build_record(
    db: Session,
    *,
    validation_id: str,
    issuer_key: ec.EllipticCurvePrivateKey,
    holder_key: ec.EllipticCurvePrivateKey,
    settings: Settings,
    now: datetime | None = None,
    summary_client: Any | None = None,
) -> Record:
    """Issue a signed record from a verified validation. Caller owns the transaction.

    Raises IssuerError with code `validation_not_found` or `not_verified`.
    """
    validation = db.get(Validation, validation_id)
    if validation is None:
        raise IssuerError("validation_not_found", f"validation {validation_id!r} does not exist")
    if validation.status not in STATUSES_ISSUABLE:
        raise IssuerError(
            "not_verified",
            f"validation {validation_id} is {validation.status}; only verified "
            "results can become records",
        )
    consent = db.get(Consent, validation.consent_id)
    if consent is None:  # pragma: no cover - foreign key makes this impossible
        raise IssuerError("validation_not_found", "the validation has no consent")
    user = db.get(User, consent.user_id)
    if user is None:  # pragma: no cover - foreign key makes this impossible
        raise IssuerError("validation_not_found", "the consent has no user")

    current = _clock(now)
    issued_at = utc_now_iso(current)
    expires_at = utc_now_iso(current + timedelta(days=RECORD_TTL_DAYS))
    result: dict[str, Any] = validation.result or {}
    sessions: list[dict[str, Any]] = result.get("sessions", [])

    summary_facts = build_fact_sheet(sessions)
    bundle = generate_summaries(summary_facts, settings, client=summary_client)
    facts: dict[str, Any] = {
        "name": user.display_name,
        "college": user.college or "",
        "skills": build_skills(sessions),
        "stats": build_stats(sessions),
        **summary_disclosure_values(bundle),
    }
    fields, sd = _build_disclosures(facts)

    record_id = "r_" + secrets.token_hex(6)
    holder_jwk = public_jwk(holder_key.public_key())
    payload = {
        "record_id": record_id,
        "schema": SCHEMA,
        "issuer": settings.issuer,
        "kid": "",  # filled below, then signed
        "issued_at": issued_at,
        "expires_at": expires_at,
        "validation": {
            "status": validation.status,
            "rules_version": validation.rules_version,
            "reviewed": bool(result.get("reviewed", False)),
        },
        "evidence_commitment": _evidence_commitment(db, consent),
        "cnf": holder_jwk,
        "_sd": sd,
    }
    payload["kid"] = kid_of(issuer_key.public_key())
    signature = sign_es256(issuer_key, canon(payload))
    record_hash = sha256_hex(canon({"payload": payload, "signature": signature}))

    record = Record(
        id=record_id,
        validation_id=validation.id,
        payload=payload,
        signature=signature,
        salts_json={"fields": fields},
        status="valid",
        issued_at=issued_at,
        record_hash=record_hash,
    )
    db.add(record)
    if user.holder_jwk is None:
        user.holder_jwk = holder_jwk
    db.flush()
    write_audit(
        db,
        actor="issuer",
        action="record.issued",
        ref=record_id,
        detail={
            "validation_id": validation.id,
            "user_id": user.id,
            "record_hash": record_hash,
            "expires_at": expires_at,
        },
        ts=issued_at,
    )
    db.flush()
    return record


def revoke_record(
    db: Session,
    record_id: str,
    *,
    reason: str,
    revoke_tx: str | None = None,
    now: datetime | None = None,
) -> Revocation:
    """Revoke a record off-chain (the on-chain revoke tx is D4, optional)."""
    record = db.get(Record, record_id)
    if record is None:
        raise IssuerError("record_not_found", f"record {record_id!r} does not exist")
    if db.get(Revocation, record_id) is not None:
        raise IssuerError("already_revoked", f"record {record_id} is already revoked")
    reason_text = reason.strip() if isinstance(reason, str) else ""
    if not reason_text:
        raise IssuerError("reason_required", "a reason is required to revoke a record")
    if revoke_tx is not None and (not isinstance(revoke_tx, str) or not revoke_tx.strip()):
        raise IssuerError("invalid_revoke_tx", "revoke_tx must be a non-empty string or null")

    timestamp = utc_now_iso(_clock(now))
    record.status = "revoked"
    revocation = Revocation(
        record_id=record_id,
        revoked_at=timestamp,
        reason=reason_text,
        revoke_tx=revoke_tx.strip() if isinstance(revoke_tx, str) else revoke_tx,
    )
    db.add(revocation)
    db.flush()
    write_audit(
        db,
        actor="issuer",
        action="record.revoked",
        ref=record_id,
        detail={"reason": reason_text, "revoke_tx": revocation.revoke_tx},
        ts=timestamp,
    )
    db.flush()
    return revocation


def revocations_public(db: Session) -> list[dict[str, Any]]:
    """The public off-chain revocation list the verifier checks live."""
    rows = db.scalars(
        select(Revocation).order_by(Revocation.revoked_at, Revocation.record_id)
    ).all()
    return [
        {
            "record_id": row.record_id,
            "revoked_at": row.revoked_at,
            "reason": row.reason,
            "revoke_tx": row.revoke_tx,
        }
        for row in rows
    ]


def issuer_document(
    issuer_key: ec.EllipticCurvePrivateKey, settings: Settings
) -> dict[str, Any]:
    """`/.well-known/issuer.json`: who signs records and with which key (spec 8.4)."""
    jwk = public_jwk(issuer_key.public_key())
    return {
        "issuer": settings.issuer,
        "keys": [{"kid": kid_of(issuer_key.public_key()), "jwk": jwk}],
    }


def record_metadata(record: Record) -> dict[str, Any]:
    """Public metadata for `GET /api/records/{id}`. Salts never leave the server."""
    payload: dict[str, Any] = record.payload
    return {
        "record_id": record.id,
        "validation_id": record.validation_id,
        "status": record.status,
        "issued_at": record.issued_at,
        "expires_at": payload.get("expires_at"),
        "record_hash": record.record_hash,
        "hideable_fields": sorted((record.salts_json or {}).get("fields", ())),
        "anchor": {
            "tx": record.anchor_tx,
            "chain_id": record.anchor_chain_id,
            "block": record.anchor_block,
            "anchored_at": record.anchored_at,
        },
    }


__all__ = [
    "DECOY_COUNT",
    "HIDEABLE_FIELDS",
    "IssuerError",
    "LIMITATIONS_TEXT",
    "MAX_DECOYS",
    "MIN_DECOYS",
    "RECORD_TTL_DAYS",
    "SCHEMA",
    "build_record",
    "build_skills",
    "build_stats",
    "issuer_document",
    "record_metadata",
    "revoke_record",
    "revocations_public",
]
