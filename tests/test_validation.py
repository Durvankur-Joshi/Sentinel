"""Validation pipeline tests: three personas, consent scoping, errors, audits."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from sentinel.config import Settings, get_settings
from sentinel.features import session_summaries_for_user
from sentinel.generator.mock_signer import MockRingsSigner
from sentinel.models import AuditLog, Consent, Event, Finding, ReviewItem, Validation
from sentinel.review import list_review_queue
from sentinel.router import route_status
from sentinel.rules import RULE_TITLES
from sentinel.scoring import score_findings
from sentinel.validation import (
    ValidationRequestError,
    findings_for_validation,
    run_validation,
)
from tests.fakes import AgentResponse, FakeClient, FakeFunctionCall
from tests.helpers import (
    consent_for_user,
    ingest_persona,
    validation_for_persona,
)

T0 = datetime(2026, 12, 26, 10, 0, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=UTC)


def _assert_no_floats(value: Any) -> None:
    if isinstance(value, float):
        raise AssertionError(f"float found in validation result: {value!r}")
    if isinstance(value, dict):
        for item in value.values():
            _assert_no_floats(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _assert_no_floats(item)


def _findings(validation: Validation) -> list[tuple[str, int, str]]:
    findings = validation.result["findings"] if validation.result else []
    return [(item["rule_id"], item["weight_bp"], item["severity"]) for item in findings]


def _stored_findings(session: Session, validation_id: str) -> list[tuple[str, int, str]]:
    return [
        (finding.rule_id, finding.weight_bp, finding.severity)
        for finding in findings_for_validation(session, validation_id)
    ]


def test_genuine_persona_is_verified_with_full_result(
    session: Session, signer: MockRingsSigner
) -> None:
    validation = validation_for_persona(
        session, signer, "genuine", 7, consent_now=T0, now=NOW
    )
    assert validation.id.startswith("v_") and len(validation.id) == 14
    assert validation.status == "verified"
    assert validation.score_bp == 8500
    assert validation.rules_version == get_settings().rules_version
    assert validation.llm_used is False
    assert validation.created_at == "2026-12-27T12:00:00Z"
    assert _stored_findings(session, validation.id) == [("R8", 1500, "low")]

    result = validation.result
    assert result is not None
    _assert_no_floats(result)
    assert set(result) == {
        "routed_status",
        "route_reasons",
        "score",
        "rules_version",
        "reviewed",
        "review",
        "sessions",
        "rules",
        "artifact_excerpts",
        "llm",
        "llm_skipped",
        "agent",
        "agent_log",
    }
    assert result["routed_status"] == "verified"
    assert result["route_reasons"]
    assert "8000" in result["route_reasons"][0]
    assert result["rules_version"] == validation.rules_version
    assert result["reviewed"] is False
    assert result["review"] is None
    assert result["llm"] is None
    assert result["llm_skipped"] == "no_api_key"
    assert result["agent"]["mode"] == "fallback"
    assert result["agent"]["fallback_used"] is True
    assert [entry["name"] for entry in result["agent_log"]] == [
        "list_consented_sessions",
        "run_rule",
        "run_rule",
        "run_rule",
        "run_rule",
        "run_rule",
        "run_rule",
        "run_rule",
        "run_rule",
        "finalize",
    ]
    assert [entry["args"]["rule_id"] for entry in result["agent_log"][1:9]] == [
        "R1",
        "R2",
        "R3",
        "R4",
        "R5",
        "R6",
        "R7",
        "R8",
    ]
    assert all(
        set(entry) == {"name", "args", "result_size", "phase", "error"}
        and entry["phase"] == "fallback"
        and isinstance(entry["result_size"], int)
        for entry in result["agent_log"]
    )
    assert result["score"] == {
        "rule_deduction_bp": 1500,
        "llm_deduction_bp": 0,
        "total_deduction_bp": 1500,
        "score_bp": 8500,
        "max_finding_bp": 1500,
        "max_rule_finding_bp": 1500,
        "llm_capped": False,
    }

    # All eight rules run and carry their numbers (the "show your work" table).
    assert [rule["rule_id"] for rule in result["rules"]] == [
        "R1",
        "R2",
        "R3",
        "R4",
        "R5",
        "R6",
        "R7",
        "R8",
    ]
    rules = {rule["rule_id"]: rule for rule in result["rules"]}
    for rule_id, rule in rules.items():
        assert rule["title"] == RULE_TITLES[rule_id]
        assert isinstance(rule["triggered"], bool)
        assert isinstance(rule["weight_bp"], int)
        assert isinstance(rule["metrics"], dict)
        assert all(isinstance(v, int) for v in rule["metrics"].values())
    assert rules["R8"]["triggered"] is True
    assert rules["R8"]["weight_bp"] == 1500
    assert set(rules["R8"]["metrics"]) == {
        "skills_claimed",
        "skills_under_supported",
        "difficulty_jump_pairs",
    }
    # Seed 7's genuine story has under-supported claimed skills and some
    # steep difficulty jumps; either signal trips R8 (both share one weight).
    assert rules["R8"]["metrics"]["skills_under_supported"] >= 1
    assert rules["R6"]["triggered"] is False
    assert rules["R6"]["weight_bp"] == 0

    # Sessions and timelines only cover consented sessions.
    summaries = session_summaries_for_user(session, "u_demo_genuine")
    consent = session.get(Consent, validation.consent_id)
    assert consent is not None
    assert {s["session_id"] for s in result["sessions"]} == set(consent.session_ids)
    assert len(result["sessions"]) == len(summaries)
    session_ids_in_events: set[str] = set()
    for session_payload in result["sessions"]:
        assert session_payload["events_count"] == len(session_payload["events"])
        assert session_payload["span_s"] >= 0
        for event in session_payload["events"]:
            event_id = event["event_id"]
            session_ids_in_events.add(event_id)
            assert event["event_id"].startswith("e_")
            assert set(event) >= {
                "seq",
                "type",
                "started_at",
                "ended_at",
                "duration_s",
                "difficulty",
                "completed",
                "success",
                "actions",
                "gap_cv_milli",
                "artifact_chars",
            }
    assert len(session_ids_in_events) == sum(
        s["events_count"] for s in result["sessions"]
    )

    # Excerpts are bounded slices of artifacts cited by findings.
    cited = {
        ref
        for finding in findings_for_validation(session, validation.id)
        for ref in finding.evidence_refs
    }
    for excerpt in result["artifact_excerpts"]:
        assert excerpt["event_id"] in cited
        assert len(excerpt["text"]) <= 500
        assert isinstance(excerpt["truncated"], bool)
        if excerpt["truncated"]:
            assert len(excerpt["text"]) == 500
        assert excerpt["artifact_sha"] is None or len(excerpt["artifact_sha"]) == 64

    # No review item/queue entry for a verified case.
    assert (
        session.scalars(
            select(ReviewItem).where(ReviewItem.validation_id == validation.id)
        ).all()
        == []
    )
    actions = session.scalars(select(AuditLog.action).order_by(AuditLog.id)).all()
    assert actions == [
        "ingest.verified",
        "consent.created",
        "validation.checking",
        "validation.completed",
    ]
    completed = session.scalars(
        select(AuditLog).where(AuditLog.action == "validation.completed")
    ).one()
    assert completed.actor == "validator"
    assert completed.ref == validation.id
    assert completed.ts == validation.created_at
    assert completed.detail == {
        "consent_id": validation.consent_id,
        "user_id": "u_demo_genuine",
        "status": "verified",
        "score_bp": 8500,
        "rules_version": validation.rules_version,
        "findings": [{"rule_id": "R8", "weight_bp": 1500}],
        "review_item_id": None,
    }


def test_padded_persona_needs_review_and_is_queued(
    session: Session, signer: MockRingsSigner
) -> None:
    validation = validation_for_persona(
        session, signer, "padded", 7, consent_now=T0, now=NOW
    )
    assert validation.status == "needs_review"
    assert validation.score_bp == 4000
    assert _stored_findings(session, validation.id) == [
        ("R4", 2000, "medium"),
        ("R6", 4000, "high"),
    ]
    result = validation.result
    assert result is not None
    _assert_no_floats(result)
    assert result["routed_status"] == "needs_review"
    assert "single" in " ".join(result["route_reasons"])
    assert result["score"]["rule_deduction_bp"] == 6000
    assert result["score"]["llm_deduction_bp"] == 0
    assert result["score"]["total_deduction_bp"] == 6000
    assert result["score"]["score_bp"] == 4000
    assert result["score"]["max_finding_bp"] == 4000
    assert result["score"]["max_rule_finding_bp"] == 4000
    assert result["score"]["llm_capped"] is False
    assert result["reviewed"] is False
    assert result["review"] is None
    assert result["llm"] is None
    # Padded triggers the LLM reviewer (R6), but no API key is configured here.
    assert result["llm_skipped"] == "no_api_key"
    assert result["agent_log"]
    assert result["agent"]["mode"] == "fallback"

    rules = {rule["rule_id"]: rule for rule in result["rules"]}
    triggered = [rule_id for rule_id, rule in rules.items() if rule["triggered"]]
    assert triggered == ["R4", "R6"]
    assert rules["R4"]["weight_bp"] == 2000
    assert rules["R4"]["metrics"]["idle_share_bp"] > 6000
    assert rules["R4"]["metrics"]["d1_share_bp"] > 7000
    assert rules["R6"]["weight_bp"] == 4000
    assert rules["R6"]["metrics"]["strong_pairs"] >= 1
    assert rules["R6"]["metrics"]["max_jaccard_bp"] >= 8000

    findings = findings_for_validation(session, validation.id)
    cited = {ref for finding in findings for ref in finding.evidence_refs}
    excerpts = result["artifact_excerpts"]
    assert excerpts
    excerpt_ids = {excerpt["event_id"] for excerpt in excerpts}
    assert excerpt_ids <= cited
    r6 = next(finding for finding in findings if finding.rule_id == "R6")
    assert set(r6.evidence_refs) <= excerpt_ids
    assert all(len(excerpt["text"]) <= 500 for excerpt in excerpts)
    assert all(
        excerpt["truncated"] == (len(excerpt["text"]) == 500) for excerpt in excerpts
    )

    items = session.scalars(
        select(ReviewItem).where(ReviewItem.validation_id == validation.id)
    ).all()
    assert len(items) == 1
    item = items[0]
    assert item.id.startswith("ri_") and len(item.id) == 15
    assert item.state == "pending"
    assert item.reviewer is None
    assert item.decision is None
    assert item.note is None
    assert item.decided_at is None

    actions = session.scalars(select(AuditLog.action).order_by(AuditLog.id)).all()
    assert actions == [
        "ingest.verified",
        "consent.created",
        "validation.checking",
        "review.queued",
        "validation.completed",
    ]
    queued = session.scalars(
        select(AuditLog).where(AuditLog.action == "review.queued")
    ).one()
    assert queued.actor == "router"
    assert queued.ref == item.id
    assert queued.detail == {
        "validation_id": validation.id,
        "status": "needs_review",
        "score_bp": 4000,
    }
    completed = session.scalars(
        select(AuditLog).where(AuditLog.action == "validation.completed")
    ).one()
    assert completed.detail["review_item_id"] == item.id
    assert completed.detail["status"] == "needs_review"


def test_scripted_fake_persona_is_flagged_without_review(
    session: Session, signer: MockRingsSigner
) -> None:
    validation = validation_for_persona(
        session, signer, "scripted_fake", 7, consent_now=T0, now=NOW
    )
    assert validation.status == "flagged"
    assert validation.score_bp == 0
    assert _stored_findings(session, validation.id) == [
        ("R1", 3500, "medium"),
        ("R2", 2500, "medium"),
        ("R4", 2000, "medium"),
        ("R6", 4000, "high"),
        ("R7", 2500, "medium"),
    ]
    result = validation.result
    assert result is not None
    _assert_no_floats(result)
    assert result["routed_status"] == "flagged"
    assert result["score"] == {
        "rule_deduction_bp": 14500,
        "llm_deduction_bp": 0,
        "total_deduction_bp": 10000,
        "score_bp": 0,
        "max_finding_bp": 4000,
        "max_rule_finding_bp": 4000,
        "llm_capped": False,
    }
    assert result["reviewed"] is False
    assert result["review"] is None
    assert "do not need a human" in result["route_reasons"][0]
    assert 4 <= len(result["sessions"]) <= 6
    rules = {rule["rule_id"]: rule for rule in result["rules"]}
    assert [rule_id for rule_id, rule in rules.items() if rule["triggered"]] == [
        "R1",
        "R2",
        "R4",
        "R6",
        "R7",
    ]
    assert rules["R7"]["metrics"]["max_completed_in_60min"] > 40
    assert (
        session.scalars(
            select(ReviewItem).where(ReviewItem.validation_id == validation.id)
        ).all()
        == []
    )
    assert list_review_queue(session, now=NOW) == []
    assert result["llm"] is None
    assert result["llm_skipped"] == "not_triggered"
    actions = session.scalars(select(AuditLog.action).order_by(AuditLog.id)).all()
    assert actions == [
        "ingest.verified",
        "consent.created",
        "validation.checking",
        "validation.completed",
    ]


def test_three_personas_in_one_database(
    session: Session, signer: MockRingsSigner
) -> None:
    batches = {
        persona: ingest_persona(session, signer, persona, 7)
        for persona in ("genuine", "padded", "scripted_fake")
    }
    assert len({batch["batch_id"] for batch in batches.values()}) == 3
    validations = {}
    for persona in ("genuine", "padded", "scripted_fake"):
        sessions = [
            s.session_id
            for s in session_summaries_for_user(session, f"u_demo_{persona}")
            if s.batch_id == batches[persona]["batch_id"]
        ]
        consent = consent_for_user(
            session, f"u_demo_{persona}", sessions, now=T0, purpose=f"Review {persona}"
        )
        validations[persona] = run_validation(
            session, consent.id, rules_version="2026.12-a", now=NOW
        )
    assert {p: v.status for p, v in validations.items()} == {
        "genuine": "verified",
        "padded": "needs_review",
        "scripted_fake": "flagged",
    }
    assert {p: v.score_bp for p, v in validations.items()} == {
        "genuine": 8500,
        "padded": 4000,
        "scripted_fake": 0,
    }
    assert len({v.id for v in validations.values()}) == 3
    assert len({v.consent_id for v in validations.values()}) == 3
    total_events = session.scalar(select(func.count()).select_from(Event))
    assert total_events == sum(len(batch["events"]) for batch in batches.values())
    completed = session.scalar(
        select(func.count())
        .select_from(AuditLog)
        .where(AuditLog.action == "validation.completed")
    )
    assert completed == 3
    assert len(list_review_queue(session, now=NOW)) == 1


def test_consent_scope_limits_rules_to_listed_sessions(
    session: Session, signer: MockRingsSigner
) -> None:
    first_batch = ingest_persona(session, signer, "genuine", 0)
    second_batch = ingest_persona(session, signer, "genuine", 1)
    token_a = first_batch["batch_id"][2:]
    token_b = second_batch["batch_id"][2:]
    assert token_a != token_b
    summaries = session_summaries_for_user(session, "u_demo_genuine")
    first_sessions = [s for s in summaries if s.batch_id == first_batch["batch_id"]]
    second_sessions = [s for s in summaries if s.batch_id == second_batch["batch_id"]]
    assert len(first_sessions) >= 8 and len(second_sessions) >= 8
    chosen = [summary.session_id for summary in first_sessions[:3]]

    consent = consent_for_user(session, "u_demo_genuine", chosen, now=T0)
    validation = run_validation(session, consent.id, now=NOW)
    assert validation.status == "verified"
    assert validation.score_bp == 8500
    result = validation.result
    assert result is not None
    assert [s["session_id"] for s in result["sessions"]] == chosen
    event_ids = [
        event["event_id"] for s in result["sessions"] for event in s["events"]
    ]
    assert event_ids
    assert all(event_id.startswith(f"e_{token_a}_") for event_id in event_ids)
    assert not any(token_b in event_id for event_id in event_ids)
    assert all(session_id.startswith(f"s_{token_a}_") for session_id in chosen)

    rules = {rule["rule_id"]: rule for rule in result["rules"]}
    assert rules["R4"]["metrics"]["sessions"] == 3
    assert rules["R4"]["metrics"]["total_span_s"] == sum(
        summary.span_s for summary in first_sessions[:3]
    )
    assert rules["R8"]["metrics"]["skills_claimed"] >= 1
    # Nothing from the second batch leaked into stored excerpts/evidence.
    for excerpt in result["artifact_excerpts"]:
        assert excerpt["event_id"].startswith(f"e_{token_a}_")


def test_validation_refuses_missing_expired_revoked_and_empty_consents(
    session: Session, signer: MockRingsSigner
) -> None:
    ingest_persona(session, signer, "genuine", 7)
    summaries = session_summaries_for_user(session, "u_demo_genuine")
    session_ids = [summary.session_id for summary in summaries]

    with pytest.raises(ValidationRequestError) as excinfo:
        run_validation(session, "c_missing", now=T0)
    assert excinfo.value.code == "consent_not_found"

    consent = consent_for_user(session, "u_demo_genuine", session_ids[:2], now=T0, ttl_days=1)
    expired_at = T0 + timedelta(days=1)
    with pytest.raises(ValidationRequestError) as excinfo:
        run_validation(session, consent.id, now=expired_at)
    assert excinfo.value.code == "consent_inactive"
    assert "expired" in str(excinfo.value)
    # One second before expiry the same consent is still accepted.
    active = run_validation(session, consent.id, now=expired_at - timedelta(seconds=1))
    assert active.status == "verified"
    assert active.created_at == "2026-12-27T09:59:59Z"

    revoked = consent_for_user(session, "u_demo_genuine", session_ids[:1], now=T0)
    revoked.revoked = True
    session.flush()
    with pytest.raises(ValidationRequestError) as excinfo:
        run_validation(session, revoked.id, now=T0 + timedelta(hours=1))
    assert excinfo.value.code == "consent_inactive"
    assert "revoked" in str(excinfo.value)

    emptied = consent_for_user(session, "u_demo_genuine", session_ids[2:3], now=T0)
    session.execute(delete(Event).where(Event.session_id == session_ids[2]))
    session.flush()
    with pytest.raises(ValidationRequestError) as excinfo:
        run_validation(session, emptied.id, now=T0)
    assert excinfo.value.code == "no_events"

    # Only the one successful validation exists; failures wrote nothing.
    validations = session.scalars(select(Validation)).all()
    assert [v.id for v in validations] == [active.id]
    assert session.scalars(select(Finding)).all() != []  # findings belong to `active`
    assert all(f.validation_id == active.id for f in session.scalars(select(Finding)))

    with pytest.raises(ValueError):
        run_validation(session, consent.id, now=datetime(2026, 12, 2, 9, 0, 0))


def test_rules_version_is_recorded_and_result_is_deterministic(
    session: Session, signer: MockRingsSigner
) -> None:
    validation = validation_for_persona(
        session,
        signer,
        "padded",
        7,
        consent_now=T0,
        now=NOW,
        rules_version="2099.01-test",
    )
    assert validation.rules_version == "2099.01-test"
    assert validation.result is not None
    assert validation.result["rules_version"] == "2099.01-test"
    completed = session.scalars(
        select(AuditLog).where(AuditLog.action == "validation.completed")
    ).one()
    assert completed.detail["rules_version"] == "2099.01-test"

    rerun = run_validation(
        session, validation.consent_id, rules_version="2099.01-test", now=NOW
    )
    assert rerun.id != validation.id
    assert rerun.status == validation.status
    assert rerun.score_bp == validation.score_bp
    assert rerun.result == validation.result


def test_agent_finalize_hint_is_stored_but_never_trusted(
    session: Session, signer: MockRingsSigner
) -> None:
    """A Gemini-mode agent that finalizes "verified" cannot change the routed status."""
    settings = Settings(_env_file=None, gemini_api_key="")
    client = FakeClient(
        responses=[
            AgentResponse(
                [FakeFunctionCall("finalize", {"status_hint": "verified", "notes": "trust me"})]
            )
        ]
    )
    validation = validation_for_persona(
        session,
        signer,
        "padded",
        7,
        consent_now=T0,
        now=NOW,
        settings=settings,
        agent_client=client,
    )
    assert validation.status == "needs_review"
    assert validation.score_bp == 4000
    result = validation.result
    assert result is not None
    assert result["agent"]["mode"] == "gemini"
    assert result["agent"]["status_hint"] == "verified"
    assert result["agent"]["notes"] == "trust me"
    # The router recomputed the decision from findings; no review skip happened.
    assert result["routed_status"] == "needs_review"
    assert result["llm"] is None
    assert result["llm_skipped"] == "no_api_key"
    completed = session.scalars(
        select(AuditLog).where(AuditLog.action == "validation.completed")
    ).one()
    assert completed.detail["status"] == "needs_review"
    assert completed.detail["score_bp"] == 4000


def test_validation_repairs_missing_features_before_running_rules(
    session: Session, signer: MockRingsSigner
) -> None:
    ingest_persona(session, signer, "padded", 7)
    session.execute(update(Event).values(features=None))
    session.flush()
    session.expire_all()
    summaries = session_summaries_for_user(session, "u_demo_padded")
    consent = consent_for_user(
        session, "u_demo_padded", [s.session_id for s in summaries], now=T0
    )
    validation = run_validation(session, consent.id, now=NOW)
    assert validation.status == "needs_review"
    assert validation.score_bp == 4000
    rows = session.scalars(select(Event)).all()
    assert rows and all(row.features is not None for row in rows)


def test_router_and_scoring_agree_with_stored_validation(
    session: Session, signer: MockRingsSigner
) -> None:
    """The decision is recomputed by code from stored findings, not trusted hints."""
    validation = validation_for_persona(
        session, signer, "padded", 7, consent_now=T0, now=NOW
    )
    stored = findings_for_validation(session, validation.id)
    breakdown = score_findings(stored)
    assert breakdown.score_bp == validation.score_bp
    assert breakdown.model_dump(mode="json") == validation.result["score"]
    decision = route_status(
        integrity_ok=True,
        score_bp=breakdown.score_bp,
        max_finding_bp=breakdown.max_finding_bp,
        total_deduction_bp=breakdown.total_deduction_bp,
    )
    assert decision.status == validation.status == validation.result["routed_status"]
    assert validation.result["routed_status"] == "needs_review"
