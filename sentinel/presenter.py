"""Holder-bound presentations (spec sections 8.3 and 10).

The worker (holder) picks which hideable fields to reveal, names the one
audience the presentation is for, and sets a short lifetime. The backend
plays the holder wallet in the prototype (stated openly in the README): it
signs the binding with `keys/holder_p256.pem`, the same key whose public JWK
is in the record's `cnf`.

A presentation is the *only* thing an employer ever receives: the signed
record, the chosen disclosures (salt + name + value) and a holder signature
over {aud, nonce, iat, exp, record_id, sdh}. Hidden fields never leave the
wallet; the binding stops the same presentation being valid for another
audience or after expiry.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy.orm import Session

from sentinel.canon import canon
from sentinel.crypto import b64u, sha256, sign_es256
from sentinel.db import utc_now_iso, write_audit
from sentinel.features import parse_ts
from sentinel.models import Presentation, Record, Revocation

MIN_TTL_MINUTES = 1
MAX_TTL_MINUTES = 7 * 24 * 60  # one week [ASSUMPTION] the spec gives no bound
MAX_AUDIENCE_CHARS = 200


class PresenterError(ValueError):
    """Presentation refused; `code` is the stable API error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _clock(now: datetime | None) -> datetime:
    current = now if now is not None else datetime.now(UTC)
    if current.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    return current


def create_presentation(
    db: Session,
    *,
    record_id: str,
    fields: list[str],
    audience: str,
    ttl_minutes: int,
    holder_key: ec.EllipticCurvePrivateKey,
    now: datetime | None = None,
) -> Presentation:
    """Build one audience-bound presentation of a record. Caller owns the transaction.

    Raises PresenterError with code `record_not_found`, `record_revoked`,
    `record_expired`, `unknown_field`, `invalid_audience` or `invalid_ttl`.
    """
    record = db.get(Record, record_id)
    if record is None:
        raise PresenterError("record_not_found", f"record {record_id!r} does not exist")
    if db.get(Revocation, record_id) is not None:
        raise PresenterError("record_revoked", f"record {record_id} has been revoked")

    current = _clock(now)
    payload: dict[str, Any] = record.payload
    expires_at = parse_ts(str(payload["expires_at"]))
    if expires_at <= current:
        raise PresenterError(
            "record_expired", f"record {record_id} expired at {payload['expires_at']}"
        )

    available = sorted((record.salts_json or {}).get("fields", {}))
    chosen = list(dict.fromkeys(fields)) if isinstance(fields, list) else []
    if not chosen or any(not isinstance(name, str) or not name for name in chosen):
        raise PresenterError("unknown_field", "fields must be a non-empty list of field names")
    unknown = [name for name in chosen if name not in available]
    if unknown:
        raise PresenterError(
            "unknown_field",
            f"unknown or no longer available fields: {', '.join(unknown)}; "
            f"available: {', '.join(available)}",
        )

    audience_text = audience.strip() if isinstance(audience, str) else ""
    if not audience_text or len(audience_text) > MAX_AUDIENCE_CHARS:
        raise PresenterError(
            "invalid_audience",
            f"audience must be 1 to {MAX_AUDIENCE_CHARS} characters",
        )
    if isinstance(ttl_minutes, bool) or not isinstance(ttl_minutes, int):
        raise PresenterError("invalid_ttl", "ttl_minutes must be an integer")
    if not MIN_TTL_MINUTES <= ttl_minutes <= MAX_TTL_MINUTES:
        raise PresenterError(
            "invalid_ttl",
            f"ttl_minutes must be between {MIN_TTL_MINUTES} and {MAX_TTL_MINUTES}",
        )

    stored_fields: dict[str, list[Any]] = (record.salts_json or {}).get("fields", {})
    disclosures = [stored_fields[name] for name in sorted(chosen)]

    aud = audience_text
    nonce = b64u(secrets.token_bytes(16))
    iat = int(current.timestamp())
    exp = iat + ttl_minutes * 60
    sdh = digest_of_disclosures(disclosures)
    binding = {
        "aud": aud,
        "nonce": nonce,
        "iat": iat,
        "exp": exp,
        "record_id": record.id,
        "sdh": sdh,
        "sig": sign_binding(holder_key, aud, nonce, iat, exp, record.id, sdh),  # noqa: E501
    }

    presentation_id = "p_" + secrets.token_hex(6)
    body = {
        "record": {"payload": payload, "signature": record.signature},
        "disclosures": disclosures,
        "binding": binding,
    }
    presentation = Presentation(
        id=presentation_id,
        record_id=record.id,
        audience=aud,
        nonce=nonce,
        expires_at=utc_now_iso(current + timedelta(minutes=ttl_minutes)),
        body=body,
        created_at=utc_now_iso(current),
    )
    db.add(presentation)
    db.flush()
    write_audit(
        db,
        actor="holder",
        action="presentation.created",
        ref=presentation_id,
        detail={
            "record_id": record.id,
            "fields": sorted(chosen),
            "audience": aud,
            "expires_at": presentation.expires_at,
        },
        ts=presentation.created_at,
    )
    db.flush()
    return presentation


def binding_message(
    aud: str, nonce: str, iat: int, exp: int, record_id: str, sdh: str
) -> bytes:
    """canon({aud, nonce, iat, exp, record_id, sdh}) - the exact bytes the holder signs."""
    return canon(
        {"aud": aud, "exp": exp, "iat": iat, "nonce": nonce, "record_id": record_id, "sdh": sdh}
    )


def sign_binding(
    holder_key: ec.EllipticCurvePrivateKey,
    aud: str,
    nonce: str,
    iat: int,
    exp: int,
    record_id: str,
    sdh: str,
) -> str:
    """Holder ES256 signature over the binding message."""
    return sign_es256(holder_key, binding_message(aud, nonce, iat, exp, record_id, sdh))


def digest_of_disclosures(disclosures: list[list[Any]]) -> str:
    """sdh = b64u(sha256(canon(disclosures))) (spec 8.3)."""
    return b64u(sha256(canon(disclosures)))


__all__ = [
    "MAX_AUDIENCE_CHARS",
    "MAX_TTL_MINUTES",
    "MIN_TTL_MINUTES",
    "PresenterError",
    "binding_message",
    "create_presentation",
    "digest_of_disclosures",
]
