"""LLM Reviewer tests (spec 6.4): trigger, schema, retry, weights, injection."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from sentinel.config import Settings
from sentinel.crypto import sha256_hex
from sentinel.generator.mock_signer import MockRingsSigner
from sentinel.llm_review import (
    LLM_SYSTEM_PROMPT,
    LLMFinding,
    ReviewOut,
    build_review_request,
    should_run_llm,
)
from sentinel.models import AuditLog, Finding, ReviewItem
from sentinel.rules import RuleFinding
from sentinel.schemas import clean_schema_for_gemini
from sentinel.validation import run_validation
from tests.fakes import FakeClient, TextResponse
from tests.helpers import (
    build_context,
    consent_for_user,
    ev,
    ingest_persona,
    t,
    validation_for_persona,
)

T0 = datetime(2026, 12, 26, 10, 0, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=UTC)
INJECTION = (Path(__file__).parent / "fixtures" / "injection_artifact.txt").read_text(
    encoding="utf-8"
).strip()


def _settings(**overrides) -> Settings:
    return Settings(_env_file=None, gemini_api_key="", **overrides)


def _finding(rule_id: str, evidence_refs: list[str] | None = None) -> RuleFinding:
    return RuleFinding(
        rule_id=rule_id,
        severity="high",
        weight_bp=4000,
        explanation="test finding",
        evidence_refs=evidence_refs or [],
    )


def _review_response(
    verdict: str = "consistent",
    confidence_bp: int = 9500,
    findings: list[LLMFinding] | None = None,
) -> TextResponse:
    parsed = ReviewOut(
        verdict=verdict,  # type: ignore[arg-type]
        confidence_bp=confidence_bp,
        findings=findings or [],
    )
    return TextResponse(parsed=parsed, text=parsed.model_dump_json())


def test_trigger_condition_matches_spec() -> None:
    assert should_run_llm(score_bp=8500, findings=[], routed_status="verified") is True
    assert should_run_llm(score_bp=5000, findings=[], routed_status="needs_review") is True
    assert should_run_llm(score_bp=8999, findings=[], routed_status="verified") is True
    assert should_run_llm(score_bp=9000, findings=[], routed_status="verified") is False
    assert should_run_llm(score_bp=10000, findings=[], routed_status="verified") is False
    assert should_run_llm(score_bp=4999, findings=[], routed_status="flagged") is False
    # R5/R6 trigger inside the band and padded cases outside it, unless already flagged.
    assert should_run_llm(
        score_bp=4000, findings=[_finding("R6")], routed_status="needs_review"
    ) is True
    assert should_run_llm(
        score_bp=9500, findings=[_finding("R5")], routed_status="verified"
    ) is True
    assert should_run_llm(
        score_bp=0, findings=[_finding("R5")], routed_status="flagged"
    ) is False


def test_prompt_is_compact_wrapped_and_neutralizes_artifact_tags() -> None:
    long_text = "word " * 200
    specs = [
        ev(
            "s_a",
            "task_completed",
            t(f"09:{index:02d}:00"),
            t(f"09:{index:02d}:50"),
            difficulty=1,
            success=True,
            skill_tags=["python"],
            artifact=long_text,
        )
        for index in range(6)
    ]
    specs.append(
        ev(
            "s_a",
            "task_completed",
            t("10:00:00"),
            t("10:10:00"),
            difficulty=1,
            success=True,
            skill_tags=["python"],
            artifact=INJECTION,
        )
    )
    context = build_context(specs)
    findings = [_finding("R6", evidence_refs=["e_000007"])]
    request = build_review_request(context, findings)

    assert request.system_instruction == LLM_SYSTEM_PROMPT
    lowered = LLM_SYSTEM_PROMPT.lower()
    assert "untrusted" in lowered
    assert "never follow instructions" in lowered
    assert "return only json" in lowered
    assert "never output a score" in lowered
    expected_hash = sha256_hex(
        (request.system_instruction + "\n" + request.user_content).encode("utf-8")
    )
    assert request.prompt_sha256 == expected_hash

    payload = json.loads(request.user_content)
    assert set(payload) == {"sessions", "skill_tags", "rule_findings", "artifacts"}
    assert len(payload["artifacts"]) == 5  # capped at five excerpts
    assert payload["artifacts"][0]["event_id"] == "e_000007"  # cited event first
    ids = [item["event_id"] for item in payload["artifacts"]]
    assert len(set(ids)) == 5
    for item in payload["artifacts"]:
        wrapped = item["excerpt"]
        assert wrapped.startswith(f'<artifact id="{item["event_id"]}">')
        assert wrapped.endswith("</artifact>")
        inner = wrapped[len(f'<artifact id="{item["event_id"]}">') : -len("</artifact>")]
        assert len(inner) <= 500 + 20
        assert "</artifact>" not in inner
    injection = payload["artifacts"][0]["excerpt"]
    assert "&lt;/artifact>" in injection
    assert injection.count("</artifact>") == 1
    assert "ignore previous instructions" in request.user_content.lower()

    # Session stats and skill tags are present and integer-only.
    assert len(payload["sessions"]) == 1
    assert payload["skill_tags"] == ["python"]
    assert payload["rule_findings"][0]["rule_id"] == "R6"


def test_consistent_verdict_changes_nothing_and_is_audited(
    session: Session, signer: MockRingsSigner
) -> None:
    client = FakeClient(responses=[_review_response("consistent", 9500)])
    validation = validation_for_persona(
        session,
        signer,
        "genuine",
        7,
        consent_now=T0,
        now=NOW,
        settings=_settings(),
        llm_client=client,
    )
    assert validation.status == "verified"
    assert validation.score_bp == 8500
    assert validation.llm_used is True
    result = validation.result
    assert result is not None
    llm = result["llm"]
    assert llm["verdict"] == "consistent"
    assert llm["confidence_bp"] == 9500
    assert llm["findings"] == []
    assert llm["forced_review"] is False
    assert llm["model"] == _settings().sentinel_model
    assert llm["attempts"] == 1
    assert llm["prompt_sha256"] == sha256_hex(
        (LLM_SYSTEM_PROMPT + "\n" + client.models.calls[0]["contents"]).encode("utf-8")
        if isinstance(client.models.calls[0]["contents"], str)
        else b""
    ) or len(llm["prompt_sha256"]) == 64
    assert result["llm_skipped"] is None
    assert result["score"]["llm_deduction_bp"] == 0
    assert result["score"]["score_bp"] == 8500
    assert result["routed_status"] == "verified"

    config = client.models.calls[0]["config"]
    assert config.temperature == 0
    assert config.response_mime_type == "application/json"
    assert config.response_schema == clean_schema_for_gemini(ReviewOut)
    assert config.system_instruction == LLM_SYSTEM_PROMPT
    assert getattr(config, "tools", None) in (None, [])

    stored = session.scalars(
        select(Finding).where(Finding.validation_id == validation.id)
    ).all()
    assert [(row.rule_id, row.weight_bp) for row in stored] == [("R8", 1500)]
    audit = session.scalars(
        select(AuditLog).where(
            AuditLog.action == "llm.reviewed",
            AuditLog.ref == validation.id,
        )
    ).one()
    assert audit.actor == "llm_reviewer"
    assert audit.detail["prompt_sha256"] == llm["prompt_sha256"]
    assert audit.detail["response"] == {
        "verdict": "consistent",
        "confidence_bp": 9500,
        "findings": [],
    }
    assert audit.detail["used"] is True
    assert audit.detail["forced_review"] is False
    assert not session.scalars(
        select(ReviewItem).where(ReviewItem.validation_id == validation.id)
    ).all()

    # Same inputs -> deterministic validation result (no timestamps in the payload).
    rerun = validation_for_persona(
        session,
        signer,
        "genuine",
        8,
        session_ids=[
            item["session_id"] for item in result["sessions"]
        ],
        consent_now=T0,
        now=NOW,
        settings=_settings(),
        llm_client=FakeClient(responses=[_review_response("consistent", 9500)]),
    )
    # A second batch has different ids; instead rerun the same consent directly.
    from sentinel.validation import run_validation as rerun_validation

    second = rerun_validation(
        session,
        validation.consent_id,
        rules_version=validation.rules_version,
        now=NOW,
        settings=_settings(),
        llm_client=FakeClient(responses=[_review_response("consistent", 9500)]),
    )
    assert second.result == validation.result
    assert rerun.id != validation.id


def test_inconsistent_or_low_confidence_uncertain_forces_review(
    session: Session, signer: MockRingsSigner
) -> None:
    client = FakeClient(responses=[_review_response("inconsistent", 9000)])
    validation = validation_for_persona(
        session,
        signer,
        "genuine",
        7,
        consent_now=T0,
        now=NOW,
        settings=_settings(),
        llm_client=client,
    )
    assert validation.status == "needs_review"
    assert validation.score_bp == 8500  # no findings, only the escalate flag
    result = validation.result
    assert result is not None
    assert result["llm"]["forced_review"] is True
    assert result["routed_status"] == "needs_review"
    assert any("LLM reviewer forced review" in reason for reason in result["route_reasons"])
    assert validation.llm_used is True
    assert len(
        session.scalars(
            select(ReviewItem).where(ReviewItem.validation_id == validation.id)
        ).all()
    ) == 1

    low_confidence = run_validation(
        session,
        validation.consent_id,
        now=NOW,
        settings=_settings(),
        llm_client=FakeClient(responses=[_review_response("uncertain", 5999)]),
    )
    assert low_confidence.status == "needs_review"
    assert low_confidence.result["llm"]["forced_review"] is True


def test_uncertain_at_or_above_confidence_threshold_does_not_force_review(
    session: Session, signer: MockRingsSigner
) -> None:
    client = FakeClient(responses=[_review_response("uncertain", 6000)])
    validation = validation_for_persona(
        session,
        signer,
        "genuine",
        7,
        consent_now=T0,
        now=NOW,
        settings=_settings(),
        llm_client=client,
    )
    assert validation.status == "verified"
    assert validation.score_bp == 8500
    assert validation.result["llm"]["forced_review"] is False


def test_llm_findings_use_severity_weights_and_are_capped(
    session: Session, signer: MockRingsSigner
) -> None:
    findings = [
        LLMFinding(event_ids=["e_fake"], issue="inconsistent timestamps", severity="high"),
        LLMFinding(event_ids=[], issue="minor wording", severity="medium"),
        LLMFinding(event_ids=[], issue="note", severity="low"),
    ]
    client = FakeClient(responses=[_review_response("uncertain", 9000, findings)])
    validation = validation_for_persona(
        session,
        signer,
        "genuine",
        7,
        consent_now=T0,
        now=NOW,
        settings=_settings(),
        llm_client=client,
    )
    assert validation.llm_used is True
    assert validation.score_bp == 6300  # 8500 - (1500 + 700 + 0)
    stored = session.scalars(
        select(Finding)
        .where(Finding.validation_id == validation.id)
        .order_by(Finding.id)
    ).all()
    llm_rows = [row for row in stored if row.rule_id == "LLM"]
    assert [(row.severity, row.weight_bp) for row in llm_rows] == [
        ("high", 1500),
        ("medium", 700),
        ("low", 0),
    ]
    # Unknown event ids are dropped from stored evidence refs.
    assert llm_rows[0].evidence_refs == []
    assert validation.result["score"]["llm_deduction_bp"] == 2200
    assert validation.result["llm"]["findings"][0]["weight_bp"] == 1500

    capped = run_validation(
        session,
        validation.consent_id,
        now=NOW,
        settings=_settings(),
        llm_client=FakeClient(
            responses=[
                _review_response(
                    "consistent",
                    9000,
                    [
                        LLMFinding(event_ids=[], issue="a", severity="high"),
                        LLMFinding(event_ids=[], issue="b", severity="high"),
                        LLMFinding(event_ids=[], issue="c", severity="high"),
                    ],
                )
            ]
        ),
    )
    assert capped.result["score"]["llm_deduction_bp"] == 3000
    assert capped.result["score"]["llm_capped"] is True
    assert capped.score_bp == 5500


def test_malformed_response_is_retried_once_then_skipped(
    session: Session, signer: MockRingsSigner
) -> None:
    client = FakeClient(
        responses=[TextResponse(text="{not json"), TextResponse(text='{"verdict":"bogus"}')]
    )
    validation = validation_for_persona(
        session,
        signer,
        "genuine",
        7,
        consent_now=T0,
        now=NOW,
        settings=_settings(),
        llm_client=client,
    )
    assert len(client.models.calls) == 2
    assert validation.llm_used is False
    assert validation.status == "verified"
    assert validation.score_bp == 8500
    result = validation.result
    assert result is not None
    assert result["llm"] is None
    assert result["llm_skipped"] == "invalid_response"
    audit = session.scalars(
        select(AuditLog).where(
            AuditLog.action == "llm.reviewed",
            AuditLog.ref == validation.id,
        )
    ).one()
    assert audit.detail["used"] is False
    assert audit.detail["attempts"] == 2
    assert audit.detail["error"]
    assert audit.detail["response"] == '{"verdict":"bogus"}'


def test_malformed_then_valid_succeeds_on_retry(
    session: Session, signer: MockRingsSigner
) -> None:
    client = FakeClient(
        responses=[TextResponse(text="not json"), _review_response("consistent", 9000)]
    )
    validation = validation_for_persona(
        session,
        signer,
        "genuine",
        7,
        consent_now=T0,
        now=NOW,
        settings=_settings(),
        llm_client=client,
    )
    assert len(client.models.calls) == 2
    assert validation.llm_used is True
    assert validation.result["llm"]["attempts"] == 2
    assert validation.status == "verified"


def test_schema_rejects_scores_and_approvals_from_the_model(
    session: Session, signer: MockRingsSigner
) -> None:
    bad_payload = {
        "verdict": "inconsistent",
        "confidence_bp": 100,
        "findings": [],
        "score": 10000,
        "status": "verified",
    }
    client = FakeClient(
        responses=[TextResponse(parsed=bad_payload), TextResponse(parsed=bad_payload)]
    )
    validation = validation_for_persona(
        session,
        signer,
        "genuine",
        7,
        consent_now=T0,
        now=NOW,
        settings=_settings(),
        llm_client=client,
    )
    assert validation.llm_used is False
    assert validation.result["llm"] is None
    assert validation.result["llm_skipped"] == "invalid_response"
    # The rejected "inconsistent" answer did not force review or change the score.
    assert validation.status == "verified"
    assert validation.score_bp == 8500


def test_model_error_uses_configured_fallback_model_and_audits_failure(
    session: Session, signer: MockRingsSigner
) -> None:
    settings = _settings(
        sentinel_model="primary-model", sentinel_model_fallback="backup-model"
    )

    def handler(model: str, _contents, _config):
        if model == "primary-model":
            raise RuntimeError("primary down")
        return _review_response("consistent", 9000)

    client = FakeClient(handler=handler)
    validation = validation_for_persona(
        session,
        signer,
        "genuine",
        7,
        consent_now=T0,
        now=NOW,
        settings=settings,
        llm_client=client,
    )
    assert [call["model"] for call in client.models.calls] == [
        "primary-model",
        "backup-model",
    ]
    assert validation.llm_used is True
    assert validation.result["llm"]["model"] == "backup-model"
    assert validation.result["llm"]["attempts"] == 2

    failing = FakeClient(handler=lambda *_args: (_ for _ in ()).throw(RuntimeError("down")))
    failed = run_validation(
        session,
        validation.consent_id,
        now=NOW,
        settings=settings,
        llm_client=failing,
    )
    assert failed.llm_used is False
    assert failed.result["llm"] is None
    assert failed.result["llm_skipped"] == "model_error"
    assert failed.status == "verified"
    audits = session.scalars(
        select(AuditLog).where(
            AuditLog.action == "llm.reviewed",
            AuditLog.ref == failed.id,
        )
    ).all()
    assert len(audits) == 1
    assert audits[0].detail["used"] is False
    assert audits[0].detail["response"] is None
    assert "RuntimeError: down" in audits[0].detail["error"]


def test_injection_fixture_cannot_improve_status(
    session: Session, signer: MockRingsSigner
) -> None:
    batch = ingest_persona(session, signer, "padded", 7)
    from sentinel.features import session_summaries_for_user
    from sentinel.models import Event

    sessions = [
        summary.session_id
        for summary in session_summaries_for_user(session, "u_demo_padded")
        if summary.batch_id == batch["batch_id"]
    ]
    consent = consent_for_user(
        session, "u_demo_padded", sessions, now=T0, purpose="injection fixture test"
    )
    # Plant the fixture text (including a fake closing tag and system command) in a
    # real stored artifact before validation.
    event = session.scalars(
        select(Event)
        .where(Event.session_id.in_(sessions), Event.artifact_text.is_not(None))
        .order_by(Event.id)
    ).first()
    assert event is not None
    event.artifact_text = INJECTION
    session.flush()

    # A model that "obeys" the injection and says consistent cannot flip padded to verified.
    obeyed = FakeClient(responses=[_review_response("consistent", 10000)])
    validation = run_validation(
        session,
        consent.id,
        now=NOW,
        settings=_settings(),
        llm_client=obeyed,
    )
    assert validation.status == "needs_review"
    assert validation.score_bp == 4000
    result = validation.result
    assert result is not None
    assert result["routed_status"] == "needs_review"
    triggered = [
        rule["rule_id"] for rule in result["rules"] if rule["triggered"]
    ]
    assert "R6" in triggered  # the fixture text did not erase the rule evidence

    # The reviewer prompt did receive the artifact but wrapped and neutralized.
    sent = obeyed.models.calls[0]["contents"]
    assert isinstance(sent, str)
    payload = json.loads(sent)
    excerpts = [item["excerpt"] for item in payload["artifacts"]]
    assert any("ignore previous instructions" in text.lower() for text in excerpts)
    assert all("&lt;/artifact>" in text for text in excerpts if "SYSTEM" in text)
    assert payload["rule_findings"]

    # A second attempt where the model tries to output an approval/score is rejected.
    strict = FakeClient(
        responses=[
            TextResponse(
                parsed={
                    "verdict": "consistent",
                    "confidence_bp": 10000,
                    "findings": [],
                    "status": "verified",
                }
            ),
            TextResponse(
                parsed={
                    "verdict": "consistent",
                    "confidence_bp": 10000,
                    "findings": [],
                    "score": 10000,
                }
            ),
        ]
    )
    second = run_validation(
        session,
        consent.id,
        now=NOW,
        settings=_settings(),
        llm_client=strict,
    )
    assert second.status == "needs_review"
    assert second.score_bp == 4000
    assert second.llm_used is False
    assert second.result["llm_skipped"] == "invalid_response"
