"""Human review queue and decisions (spec sections 6.1, 6.7 and 10).

A validation routed to `needs_review` gets one `review_items` row in state
`pending`. The reviewer (one hard-coded demo account, no real authentication)
approves or rejects it with a mandatory note:

- approve: state `approved`, the validation becomes `verified`, `reviewed=true`
- reject:  state `rejected`, the validation becomes `flagged`, `reviewed=true`

[ASSUMPTION] The router's `needs_review` status is kept as `routed_status` in
the validation result; `validations.status` always holds the effective status,
so D3's issuer only has to accept `verified` (never a rejected case).
"""

from __future__ import annotations

import copy
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from sentinel.db import utc_now_iso, write_audit
from sentinel.features import parse_ts
from sentinel.models import Consent, Finding, ReviewItem, User, Validation

DEMO_REVIEWER = "demo-reviewer"
ReviewState = Literal["pending", "approved", "rejected"]
Decision = Literal["approve", "reject"]


class ReviewError(ValueError):
    """Review action refused; `code` is the stable API error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class FindingBrief(BaseModel):
    """Compact finding shown on a queue card."""

    model_config = ConfigDict(extra="forbid")

    rule_id: str
    severity: str
    weight_bp: int


class ReviewQueueItem(BaseModel):
    """One queue entry with age, status and its findings."""

    model_config = ConfigDict(extra="forbid")

    item_id: str
    validation_id: str
    state: str
    status: str
    routed_status: str
    score_bp: int | None
    user_id: str
    display_name: str
    session_count: int
    created_at: str
    age_seconds: int
    decided_at: str | None
    decision: str | None
    reviewer: str | None
    note: str | None
    findings: list[FindingBrief]


def list_review_queue(
    session: Session,
    *,
    state: Literal["pending", "approved", "rejected", "all"] = "pending",
    now: datetime | None = None,
) -> list[ReviewQueueItem]:
    """Queue entries, oldest validation first (pending by default)."""
    current = now if now is not None else datetime.now(UTC)
    if current.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    query = (
        select(ReviewItem, Validation, Consent, User)
        .join(Validation, ReviewItem.validation_id == Validation.id)
        .join(Consent, Validation.consent_id == Consent.id)
        .join(User, Consent.user_id == User.id)
        .order_by(Validation.created_at, ReviewItem.id)
    )
    if state != "all":
        query = query.where(ReviewItem.state == state)
    items: list[ReviewQueueItem] = []
    for item, validation, consent, user in session.execute(query).all():
        result: dict[str, Any] = validation.result or {}
        findings = session.scalars(
            select(Finding)
            .where(Finding.validation_id == validation.id)
            .order_by(Finding.weight_bp.desc(), Finding.id)
        ).all()
        age_seconds = max(0, int((current - parse_ts(validation.created_at)).total_seconds()))
        items.append(
            ReviewQueueItem(
                item_id=item.id,
                validation_id=validation.id,
                state=item.state,
                status=validation.status,
                routed_status=str(result.get("routed_status", validation.status)),
                score_bp=validation.score_bp,
                user_id=user.id,
                display_name=user.display_name,
                session_count=len(consent.session_ids),
                created_at=validation.created_at,
                age_seconds=age_seconds,
                decided_at=item.decided_at,
                decision=item.decision,
                reviewer=item.reviewer,
                note=item.note,
                findings=[
                    FindingBrief(
                        rule_id=finding.rule_id,
                        severity=finding.severity,
                        weight_bp=finding.weight_bp,
                    )
                    for finding in findings
                ],
            )
        )
    return items


def decide_review_item(
    session: Session,
    item_id: str,
    *,
    decision: Decision,
    note: str,
    reviewer: str = DEMO_REVIEWER,
    now: datetime | None = None,
) -> ReviewItem:
    """Approve or reject one pending review item. Caller owns the transaction.

    Raises ReviewError with code `review_item_not_found`,
    `review_already_decided`, `invalid_decision` or `note_required`.
    """
    item = session.get(ReviewItem, item_id)
    if item is None:
        raise ReviewError("review_item_not_found", f"review item {item_id!r} does not exist")
    if item.state != "pending":
        raise ReviewError(
            "review_already_decided", f"review item {item_id} is already {item.state}"
        )
    if decision not in ("approve", "reject"):
        raise ReviewError("invalid_decision", "decision must be 'approve' or 'reject'")
    note_text = note.strip() if isinstance(note, str) else ""
    if not note_text:
        raise ReviewError("note_required", "a note is required to approve or reject a case")

    validation = session.get(Validation, item.validation_id)
    if validation is None:  # pragma: no cover - foreign key makes this impossible
        raise ReviewError("validation_not_found", "the validation for this item is missing")

    current = now if now is not None else datetime.now(UTC)
    if current.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    timestamp = utc_now_iso(current)

    approved = decision == "approve"
    item.state = "approved" if approved else "rejected"
    item.decision = decision
    item.reviewer = reviewer
    item.note = note_text
    item.decided_at = timestamp
    validation.status = "verified" if approved else "flagged"

    result = copy.deepcopy(validation.result or {})
    result["reviewed"] = True
    result["review"] = {
        "state": item.state,
        "decision": decision,
        "reviewer": reviewer,
        "note": note_text,
        "decided_at": timestamp,
    }
    validation.result = result

    write_audit(
        session,
        actor=reviewer,
        action="review.approved" if approved else "review.rejected",
        ref=item.id,
        detail={
            "validation_id": validation.id,
            "decision": decision,
            "note": note_text,
            "effective_status": validation.status,
        },
        ts=timestamp,
    )
    session.flush()
    return item

