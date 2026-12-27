"""Review queue and decision tests: ordering, age, filters, decisions and audit."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from sentinel.features import session_summaries_for_user
from sentinel.generator.mock_signer import MockRingsSigner
from sentinel.models import AuditLog, ReviewItem, Validation
from sentinel.review import (
    DEMO_REVIEWER,
    ReviewError,
    ReviewQueueItem,
    decide_review_item,
    list_review_queue,
)
from sentinel.validation import run_validation
from tests.helpers import consent_for_user, ingest_persona, validation_for_persona

T0 = datetime(2026, 12, 26, 10, 0, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=UTC)


def _queued_case(
    session: Session,
    signer: MockRingsSigner,
    *,
    persona: str = "padded",
    seed: int = 7,
    created_at: datetime = NOW,
) -> Validation:
    return validation_for_persona(
        session, signer, persona, seed, consent_now=T0, now=created_at
    )


def test_padded_validation_creates_one_pending_queue_item(
    session: Session, signer: MockRingsSigner
) -> None:
    validation = _queued_case(session, signer)
    items = list_review_queue(session, now=NOW + timedelta(minutes=5))
    assert len(items) == 1
    item = items[0]
    assert isinstance(item, ReviewQueueItem)
    assert item.item_id.startswith("ri_")
    assert len(item.item_id) == 15
    assert item.validation_id == validation.id
    assert item.state == "pending"
    assert item.status == "needs_review"
    assert item.routed_status == "needs_review"
    assert item.score_bp == 4000
    assert item.user_id == "u_demo_padded"
    assert item.display_name == "Rohan Placeholder"
    assert item.session_count == len(validation.result["sessions"])
    assert item.session_count > 0
    assert item.created_at == "2026-12-27T12:00:00Z"
    assert item.age_seconds == 300
    assert item.decided_at is None
    assert item.decision is None
    assert item.reviewer is None
    assert item.note is None
    # Findings on the card are ordered heaviest first.
    assert [(f.rule_id, f.weight_bp, f.severity) for f in item.findings] == [
        ("R6", 4000, "high"),
        ("R4", 2000, "medium"),
    ]
    assert item.model_dump(mode="json")["item_id"] == item.item_id
    assert item.model_dump(mode="json")["findings"] == [
        {"rule_id": "R6", "severity": "high", "weight_bp": 4000},
        {"rule_id": "R4", "severity": "medium", "weight_bp": 2000},
    ]

    # The future created_at is clamped to zero age rather than going negative.
    early = list_review_queue(session, now=NOW - timedelta(hours=1))
    assert early[0].age_seconds == 0


def test_queue_is_oldest_first_and_ages_are_computed_per_item(
    session: Session, signer: MockRingsSigner
) -> None:
    first_time = datetime(2026, 12, 27, 9, 0, 0, tzinfo=UTC)
    second_time = datetime(2026, 12, 27, 11, 30, 0, tzinfo=UTC)
    first = _queued_case(session, signer, seed=0, created_at=first_time)
    second = _queued_case(session, signer, seed=1, created_at=second_time)
    geological = validation_for_persona(
        session, signer, "scripted_fake", 7, consent_now=T0, now=NOW
    )
    assert geological.status == "flagged"

    items = list_review_queue(session, now=NOW)
    assert [item.validation_id for item in items] == [first.id, second.id]
    assert [item.age_seconds for item in items] == [3 * 3600, 1800]
    assert items[0].item_id != items[1].item_id
    assert all(item.state == "pending" for item in items)

    # A narrower clock moves every age by the same amount.
    earlier = list_review_queue(session, now=NOW - timedelta(minutes=30))
    assert [item.age_seconds for item in earlier] == [3 * 3600 - 1800, 0]


def test_queue_state_filters_and_validation_must_be_queued(
    session: Session, signer: MockRingsSigner
) -> None:
    # A verified case and a flagged case never enter the review queue.
    validated = validation_for_persona(session, signer, "genuine", 7, consent_now=T0, now=NOW)
    assert validated.status == "verified"
    assert list_review_queue(session, now=NOW) == []
    assert list_review_queue(session, state="all", now=NOW) == []

    first = _queued_case(session, signer, seed=0)
    second = _queued_case(session, signer, seed=1)
    items = list_review_queue(session, state="all", now=NOW)
    assert {item.validation_id for item in items} == {first.id, second.id}

    decide_review_item(
        session, items[0].item_id, decision="approve", note="Looks fine", now=NOW
    )
    decide_review_item(
        session, items[1].item_id, decision="reject", note="Copied work", now=NOW
    )
    assert list_review_queue(session, state="pending", now=NOW) == []
    approved = list_review_queue(session, state="approved", now=NOW)
    rejected = list_review_queue(session, state="rejected", now=NOW)
    assert [item.validation_id for item in approved] == [items[0].validation_id]
    assert [item.validation_id for item in rejected] == [items[1].validation_id]
    assert len(list_review_queue(session, state="all", now=NOW)) == 2
    assert approved[0].state == "approved"
    assert approved[0].status == "verified"
    assert approved[0].routed_status == "needs_review"
    assert approved[0].decision == "approve"
    assert approved[0].reviewer == DEMO_REVIEWER
    assert approved[0].note == "Looks fine"
    assert approved[0].decided_at == "2026-12-27T12:00:00Z"
    assert rejected[0].state == "rejected"
    assert rejected[0].status == "flagged"
    assert rejected[0].routed_status == "needs_review"
    assert rejected[0].decision == "reject"


def test_approve_flow_updates_validation_result_and_writes_audit(
    session: Session, signer: MockRingsSigner
) -> None:
    validation = _queued_case(session, signer)
    item = list_review_queue(session, now=NOW)[0]

    decided = decide_review_item(
        session,
        item.item_id,
        decision="approve",
        note="  Spacing is clearly submitted work; padding is heavy but honest.  ",
        now=NOW + timedelta(minutes=10),
    )
    assert decided.state == "approved"
    assert decided.decision == "approve"
    assert decided.reviewer == DEMO_REVIEWER
    assert decided.note == "Spacing is clearly submitted work; padding is heavy but honest."
    assert decided.decided_at == "2026-12-27T12:10:00Z"
    assert decided.reviewer == "demo-reviewer"

    db_validation = session.get(Validation, validation.id)
    assert db_validation is not None
    assert db_validation.status == "verified"
    assert db_validation.score_bp == 4000  # score itself is unchanged by a human decision
    result = db_validation.result
    assert result["reviewed"] is True
    assert result["review"] == {
        "state": "approved",
        "decision": "approve",
        "reviewer": DEMO_REVIEWER,
        "note": "Spacing is clearly submitted work; padding is heavy but honest.",
        "decided_at": "2026-12-27T12:10:00Z",
    }
    # The router's original status is preserved for display, and everything
    # else in the stored result is untouched.
    assert result["routed_status"] == "needs_review"
    assert {k: v for k, v in result.items() if k not in {"reviewed", "review"}} == {
        k: v for k, v in validation.result.items() if k not in {"reviewed", "review"}
    }

    audits = session.scalars(
        select(AuditLog).where(AuditLog.action == "review.approved")
    ).all()
    assert len(audits) == 1
    audit = audits[0]
    assert audit.actor == DEMO_REVIEWER
    assert audit.ref == item.item_id
    assert audit.ts == "2026-12-27T12:10:00Z"
    assert audit.detail == {
        "validation_id": validation.id,
        "decision": "approve",
        "note": "Spacing is clearly submitted work; padding is heavy but honest.",
        "effective_status": "verified",
    }
    assert session.scalars(select(AuditLog).where(AuditLog.action == "review.rejected")).all() == []


def test_reject_flow_flags_the_validation_with_audit(
    session: Session, signer: MockRingsSigner
) -> None:
    validation = _queued_case(session, signer)
    item = list_review_queue(session, now=NOW)[0]

    decided = decide_review_item(
        session,
        item.item_id,
        decision="reject",
        note="Recycled artifact text across sessions.",
        now=NOW + timedelta(minutes=3),
    )
    assert decided.state == "rejected"
    assert decided.decision == "reject"
    db_validation = session.get(Validation, validation.id)
    assert db_validation is not None
    assert db_validation.status == "flagged"
    assert db_validation.result["reviewed"] is True
    assert db_validation.result["review"]["state"] == "rejected"
    assert db_validation.result["review"]["decision"] == "reject"
    assert db_validation.result["review"]["note"] == "Recycled artifact text across sessions."
    assert db_validation.result["routed_status"] == "needs_review"
    audit = session.scalars(
        select(AuditLog).where(AuditLog.action == "review.rejected")
    ).one()
    assert audit.actor == DEMO_REVIEWER
    assert audit.ref == item.item_id
    assert audit.detail["effective_status"] == "flagged"
    assert audit.detail["decision"] == "reject"


def test_custom_reviewer_name_is_recorded(
    session: Session, signer: MockRingsSigner
) -> None:
    _queued_case(session, signer)
    item = list_review_queue(session, now=NOW)[0]
    decided = decide_review_item(
        session,
        item.item_id,
        decision="approve",
        note="Second pair of eyes",
        reviewer="mentor-42",
        now=NOW,
    )
    assert decided.reviewer == "mentor-42"
    assert session.get(Validation, item.validation_id).result["review"]["reviewer"] == "mentor-42"


@pytest.mark.parametrize("note", ["", "   ", "\n\t ", None, 123])
def test_decision_requires_a_non_blank_note(
    session: Session, signer: MockRingsSigner, note: object
) -> None:
    validation = _queued_case(session, signer)
    item = list_review_queue(session, now=NOW)[0]
    with pytest.raises(ReviewError) as excinfo:
        decide_review_item(
            session,
            item.item_id,
            decision="approve",
            note=note,  # type: ignore[arg-type]
            now=NOW,
        )
    assert excinfo.value.code == "note_required"

    # Nothing about the case changed.
    stored = session.get(ReviewItem, item.item_id)
    assert stored.state == "pending"
    assert stored.decision is None
    assert stored.note is None
    assert stored.reviewer is None
    assert stored.decided_at is None
    assert session.get(Validation, validation.id).status == "needs_review"
    assert session.get(Validation, validation.id).result["reviewed"] is False
    decision_actions = ("review.approved", "review.rejected")
    assert (
        session.scalars(select(AuditLog).where(AuditLog.action.in_(decision_actions))).all()
        == []
    )


def test_invalid_decision_is_refused_before_anything_changes(
    session: Session, signer: MockRingsSigner
) -> None:
    _queued_case(session, signer)
    item = list_review_queue(session, now=NOW)[0]
    with pytest.raises(ReviewError) as excinfo:
        decide_review_item(
            session,
            item.item_id,
            decision="maybe",  # type: ignore[arg-type]
            note="Undecided",
            now=NOW,
        )
    assert excinfo.value.code == "invalid_decision"
    stored = session.get(ReviewItem, item.item_id)
    assert stored.state == "pending"
    assert stored.decision is None
    assert stored.note is None


def test_double_decision_is_conflict_and_keeps_first_decision(
    session: Session, signer: MockRingsSigner
) -> None:
    validation = _queued_case(session, signer)
    item = list_review_queue(session, now=NOW)[0]
    decide_review_item(session, item.item_id, decision="approve", note="First", now=NOW)

    for decision in ("approve", "reject"):
        with pytest.raises(ReviewError) as excinfo:
            decide_review_item(
                session,
                item.item_id,
                decision=decision,  # type: ignore[arg-type]
                note="Second",
                now=NOW + timedelta(hours=1),
            )
        assert excinfo.value.code == "review_already_decided"
    stored = session.get(ReviewItem, item.item_id)
    assert stored.state == "approved"
    assert stored.note == "First"
    assert stored.decided_at == "2026-12-27T12:00:00Z"
    db_validation = session.get(Validation, validation.id)
    assert db_validation.status == "verified"
    assert db_validation.result["review"]["note"] == "First"
    audits = session.scalars(
        select(AuditLog).where(AuditLog.action.in_(("review.approved", "review.rejected")))
    ).all()
    assert [audit.action for audit in audits] == ["review.approved"]


def test_unknown_item_is_not_found(session: Session, signer: MockRingsSigner) -> None:
    with pytest.raises(ReviewError) as excinfo:
        decide_review_item(
            session, "ri_does_not_exist", decision="approve", note="Nope", now=NOW
        )
    assert excinfo.value.code == "review_item_not_found"


def test_naive_clocks_are_rejected(
    session: Session, signer: MockRingsSigner
) -> None:
    with pytest.raises(ValueError):
        list_review_queue(session, now=datetime(2026, 12, 27, 12, 0, 0))
    _queued_case(session, signer)
    item = list_review_queue(session, now=NOW)[0]
    with pytest.raises(ValueError):
        decide_review_item(
            session,
            item.item_id,
            decision="approve",
            note="Naive clock",
            now=datetime(2026, 12, 27, 12, 0, 0),
        )
    assert session.get(ReviewItem, item.item_id).state == "pending"


def test_approved_then_revalidation_creates_a_fresh_decision(
    session: Session, signer: MockRingsSigner
) -> None:
    """Re-running validation on the same consent gives a new independent case."""
    ingest_persona(session, signer, "padded", 7)
    session_ids = [
        summary.session_id
        for summary in session_summaries_for_user(session, "u_demo_padded")
    ]
    consent = consent_for_user(session, "u_demo_padded", session_ids, now=T0)
    first = run_validation(session, consent.id, now=NOW)
    second = run_validation(session, consent.id, now=NOW + timedelta(minutes=1))
    assert first.id != second.id
    items = list_review_queue(session, now=NOW + timedelta(minutes=2))
    assert [item.validation_id for item in items] == [first.id, second.id]
    decide_review_item(session, items[0].item_id, decision="approve", note="OK", now=NOW)
    remaining = list_review_queue(session, now=NOW + timedelta(minutes=2))
    assert [item.validation_id for item in remaining] == [second.id]
    assert remaining[0].state == "pending"
    assert session.get(Validation, first.id).status == "verified"
    assert session.get(Validation, second.id).status == "needs_review"
