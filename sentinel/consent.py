"""Consent capture: which sessions a worker allowed, for what purpose, until when.

Consent is the only key the validation pipeline gets: rules, features and the
review console read nothing outside `consent.session_ids`. The worker can only
consent to sessions that exist in their own verified log batches.
"""

from __future__ import annotations

import secrets
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from sentinel.db import write_audit
from sentinel.features import format_ts, parse_ts, session_summaries_for_user
from sentinel.models import Consent, User

MIN_TTL_DAYS = 1
MAX_TTL_DAYS = 365


class ConsentError(ValueError):
    """Consent could not be created; `code` is the stable API error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def create_consent(
    session: Session,
    *,
    user_id: str,
    session_ids: Sequence[str],
    purpose: str,
    ttl_days: int,
    now: datetime | None = None,
) -> Consent:
    """Record the worker's consent to validate `session_ids` for `purpose`.

    The caller owns the transaction. Raises ConsentError with code
    `unknown_user`, `unknown_session` or `invalid_consent`.
    """
    if not isinstance(purpose, str) or not purpose.strip() or len(purpose.strip()) > 500:
        raise ConsentError("invalid_consent", "purpose must be 1 to 500 characters")
    if isinstance(ttl_days, bool) or not isinstance(ttl_days, int):
        raise ConsentError("invalid_consent", "ttl_days must be an integer")
    if not MIN_TTL_DAYS <= ttl_days <= MAX_TTL_DAYS:
        raise ConsentError(
            "invalid_consent",
            f"ttl_days must be between {MIN_TTL_DAYS} and {MAX_TTL_DAYS}",
        )

    user = session.get(User, user_id)
    if user is None:
        raise ConsentError("unknown_user", f"user {user_id!r} does not exist")

    ordered_sessions = list(dict.fromkeys(session_ids))
    if not ordered_sessions or any(
        not isinstance(item, str) or not item for item in ordered_sessions
    ):
        raise ConsentError("invalid_consent", "session_ids must be a non-empty list of ids")
    available = {summary.session_id for summary in session_summaries_for_user(session, user_id)}
    unknown = [item for item in ordered_sessions if item not in available]
    if unknown:
        raise ConsentError(
            "unknown_session",
            f"sessions not found in verified logs of {user_id}: {', '.join(unknown)}",
        )

    current = now if now is not None else datetime.now(UTC)
    if current.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    created_at = format_ts(current)
    expires_at = format_ts(current + timedelta(days=ttl_days))
    consent = Consent(
        id="c_" + secrets.token_hex(6),
        user_id=user_id,
        session_ids=ordered_sessions,
        purpose=purpose.strip(),
        created_at=created_at,
        expires_at=expires_at,
        revoked=False,
    )
    session.add(consent)
    session.flush()
    write_audit(
        session,
        actor="worker",
        action="consent.created",
        ref=consent.id,
        detail={
            "user_id": user_id,
            "session_ids": ordered_sessions,
            "purpose": consent.purpose,
            "created_at": created_at,
            "expires_at": expires_at,
        },
        ts=created_at,
    )
    return consent


def consent_inactive_reason(consent: Consent, *, now: datetime | None = None) -> str | None:
    """Return why a consent cannot be used right now, or None if it is active."""
    current = now if now is not None else datetime.now(UTC)
    if current.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    if consent.revoked:
        return "consent has been revoked"
    if parse_ts(consent.expires_at) <= current:
        return "consent has expired"
    return None


__all__ = [
    "MAX_TTL_DAYS",
    "MIN_TTL_DAYS",
    "ConsentError",
    "consent_inactive_reason",
    "create_consent",
]
