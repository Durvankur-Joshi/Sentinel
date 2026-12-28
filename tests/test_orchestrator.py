"""Orchestrator state machine tests (spec 6.1): transitions and audit rows."""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from sentinel.models import AuditLog
from sentinel.orchestrator import (
    ALLOWED_TRANSITIONS,
    STATE_AUDIT_ACTION,
    OrchestratorError,
    OrchestratorState,
    audit_action,
    can_transition,
    record_state,
    require_transition,
)


def test_state_machine_matches_spec_6_1() -> None:
    assert can_transition(OrchestratorState.INGESTED, OrchestratorState.CONSENTED)
    assert can_transition(OrchestratorState.CONSENTED, OrchestratorState.CHECKING)
    for target in (
        OrchestratorState.VERIFIED,
        OrchestratorState.NEEDS_REVIEW,
        OrchestratorState.FLAGGED,
        OrchestratorState.UNVERIFIABLE,
    ):
        assert can_transition(OrchestratorState.CHECKING, target)
    assert can_transition(OrchestratorState.VERIFIED, OrchestratorState.ISSUED)
    assert can_transition(OrchestratorState.NEEDS_REVIEW, OrchestratorState.REVIEW_APPROVED)
    assert can_transition(OrchestratorState.NEEDS_REVIEW, OrchestratorState.FLAGGED)
    assert can_transition(OrchestratorState.REVIEW_APPROVED, OrchestratorState.ISSUED)
    assert can_transition(OrchestratorState.ISSUED, OrchestratorState.ANCHORED)
    assert can_transition(OrchestratorState.ANCHORED, OrchestratorState.SHARED)

    # No skipping the checks or reviving terminal states.
    assert not can_transition(OrchestratorState.INGESTED, OrchestratorState.CHECKING)
    assert not can_transition(OrchestratorState.CHECKING, OrchestratorState.ISSUED)
    assert not can_transition(OrchestratorState.FLAGGED, OrchestratorState.ISSUED)
    assert not can_transition(OrchestratorState.NEEDS_REVIEW, OrchestratorState.ISSUED)
    assert not can_transition(OrchestratorState.SHARED, OrchestratorState.ISSUED)
    assert ALLOWED_TRANSITIONS[OrchestratorState.FLAGGED] == frozenset()


def test_illegal_transition_raises() -> None:
    require_transition(OrchestratorState.CHECKING, OrchestratorState.VERIFIED)
    with pytest.raises(OrchestratorError) as excinfo:
        require_transition(OrchestratorState.INGESTED, OrchestratorState.ISSUED)
    assert "INGESTED -> ISSUED" in str(excinfo.value)


def test_every_state_has_an_audit_action_and_record_state_writes_it(
    session: Session,
) -> None:
    assert set(STATE_AUDIT_ACTION) == set(OrchestratorState)
    for state in OrchestratorState:
        assert audit_action(state) == STATE_AUDIT_ACTION[state]
        assert isinstance(audit_action(state), str) and audit_action(state)

    record_state(
        session,
        actor="orchestrator",
        state=OrchestratorState.CHECKING,
        ref="v_test",
        detail={"consent_id": "c_test"},
        ts="2026-12-27T12:00:00Z",
    )
    session.flush()
    row = session.scalars(
        select(AuditLog).where(AuditLog.ref == "v_test")
    ).one()
    assert row.actor == "orchestrator"
    assert row.action == "validation.checking"
    assert row.detail == {"consent_id": "c_test"}
    assert row.ts == "2026-12-27T12:00:00Z"
