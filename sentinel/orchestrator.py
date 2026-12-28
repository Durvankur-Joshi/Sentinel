"""Deterministic orchestrator state machine (spec section 6.1).

The orchestrator is plain Python, never an LLM: it moves one case through
ingest, consent, checking, routing, review and issue, and every state change
is written to `audit_log`. Agents propose findings and hints; this module and
the router decide the state. Keeping the transition table in one place makes
it impossible for an agent or a caller to jump straight from CHECKING to
ISSUED without the checks in between.

`audit_action` maps each state to the action name already used by the API
and tests, so adding the state machine does not rename historical audit rows.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from sqlalchemy.orm import Session

from sentinel.db import write_audit


class OrchestratorState(StrEnum):
    """States of one case (spec 6.1)."""

    INGESTED = "INGESTED"
    CONSENTED = "CONSENTED"
    CHECKING = "CHECKING"
    VERIFIED = "VERIFIED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    FLAGGED = "FLAGGED"
    UNVERIFIABLE = "UNVERIFIABLE"
    REVIEW_APPROVED = "REVIEW_APPROVED"
    ISSUED = "ISSUED"
    ANCHORED = "ANCHORED"
    SHARED = "SHARED"


ALLOWED_TRANSITIONS: dict[OrchestratorState, frozenset[OrchestratorState]] = {
    OrchestratorState.INGESTED: frozenset({OrchestratorState.CONSENTED}),
    OrchestratorState.CONSENTED: frozenset({OrchestratorState.CHECKING}),
    OrchestratorState.CHECKING: frozenset(
        {
            OrchestratorState.VERIFIED,
            OrchestratorState.NEEDS_REVIEW,
            OrchestratorState.FLAGGED,
            OrchestratorState.UNVERIFIABLE,
        }
    ),
    OrchestratorState.VERIFIED: frozenset({OrchestratorState.ISSUED}),
    OrchestratorState.NEEDS_REVIEW: frozenset(
        {OrchestratorState.REVIEW_APPROVED, OrchestratorState.FLAGGED}
    ),
    OrchestratorState.REVIEW_APPROVED: frozenset({OrchestratorState.ISSUED}),
    OrchestratorState.ISSUED: frozenset({OrchestratorState.ANCHORED}),
    OrchestratorState.ANCHORED: frozenset({OrchestratorState.SHARED}),
    OrchestratorState.FLAGGED: frozenset(),
    OrchestratorState.UNVERIFIABLE: frozenset(),
    OrchestratorState.SHARED: frozenset(),
}

STATE_AUDIT_ACTION: dict[OrchestratorState, str] = {
    OrchestratorState.INGESTED: "ingest.verified",
    OrchestratorState.CONSENTED: "consent.created",
    OrchestratorState.CHECKING: "validation.checking",
    OrchestratorState.VERIFIED: "validation.completed",
    OrchestratorState.NEEDS_REVIEW: "validation.completed",
    OrchestratorState.FLAGGED: "validation.completed",
    OrchestratorState.UNVERIFIABLE: "validation.completed",
    OrchestratorState.REVIEW_APPROVED: "review.approved",
    OrchestratorState.ISSUED: "record.issued",
    OrchestratorState.ANCHORED: "record.anchored",
    OrchestratorState.SHARED: "presentation.created",
}


class OrchestratorError(ValueError):
    """An illegal state transition was attempted."""


def can_transition(
    current: OrchestratorState, target: OrchestratorState
) -> bool:
    """Whether `current -> target` is one of the spec's allowed moves."""
    return target in ALLOWED_TRANSITIONS.get(current, frozenset())


def require_transition(
    current: OrchestratorState, target: OrchestratorState
) -> None:
    """Raise OrchestratorError unless `current -> target` is allowed."""
    if not can_transition(current, target):
        raise OrchestratorError(f"invalid transition {current.value} -> {target.value}")


def audit_action(state: OrchestratorState) -> str:
    """The audit_log action name written when a case enters `state`."""
    return STATE_AUDIT_ACTION[state]


def record_state(
    session: Session,
    *,
    actor: str,
    state: OrchestratorState,
    ref: str | None,
    detail: dict[str, Any] | None = None,
    ts: str | None = None,
) -> None:
    """Append the audit row for entering `state` (caller owns the transaction)."""
    write_audit(
        session,
        actor=actor,
        action=audit_action(state),
        ref=ref,
        detail=detail,
        ts=ts,
    )


__all__ = [
    "ALLOWED_TRANSITIONS",
    "STATE_AUDIT_ACTION",
    "OrchestratorError",
    "OrchestratorState",
    "audit_action",
    "can_transition",
    "record_state",
    "require_transition",
]
