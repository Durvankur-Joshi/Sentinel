"""API tests for the D5 surface: summary endpoint, agent log, LLM advice, UI hooks."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from sentinel.app import create_app
from sentinel.config import Settings
from sentinel.db import session_scope
from sentinel.llm_review import LLMFinding, ReviewOut
from sentinel.models import Record
from sentinel.summary import (
    LIMITATIONS_BY_LANG,
    LIMITATIONS_EN,
    LIMITATIONS_HI,
    LIMITATIONS_MR,
    SummaryText,
    fixed_template_sentence,
)
from tests.fakes import FakeClient, TextResponse

RULES_VERSION = "2026.12-a-test"
T0 = datetime(2026, 12, 26, 10, 0, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=UTC)


class ApiHarness(NamedTuple):
    client: TestClient
    settings: Settings
    factory: sessionmaker[Session]
    app: FastAPI


def _settings(tmp_path: Path, keys_dir: Path, name: str = "api_d5") -> Settings:
    return Settings(
        _env_file=None,
        sentinel_db=str(tmp_path / f"{name}.db"),
        sentinel_keys_dir=str(keys_dir),
        rules_version=RULES_VERSION,
        gemini_api_key="",
    )


@pytest.fixture
def api(
    tmp_path: Path,
    keys_dir: Path,
    session_factory: sessionmaker[Session],
) -> Iterator[ApiHarness]:
    settings = _settings(tmp_path, keys_dir)
    app = create_app(settings=settings, session_factory=session_factory)
    with TestClient(app) as client:
        yield ApiHarness(
            client=client, settings=settings, factory=session_factory, app=app
        )


def _assert_error(response: Any, status: int, code: str) -> dict[str, str]:
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message"}
    assert body["error"]["code"] == code
    assert isinstance(body["error"]["message"], str) and body["error"]["message"]
    return body["error"]


def _run_validation(
    client: TestClient, persona: str = "genuine", seed: int = 7
) -> dict[str, Any]:
    ingested = client.post(f"/api/demo/ingest/{persona}", json={"seed": seed})
    assert ingested.status_code == 201, ingested.text
    user_id = ingested.json()["user_id"]
    sessions = client.get(f"/api/users/{user_id}/sessions").json()["sessions"]
    consent = client.post(
        "/api/consents",
        json={
            "user_id": user_id,
            "session_ids": [item["session_id"] for item in sessions],
            "purpose": "D5 API test",
            "ttl_days": 7,
        },
    )
    assert consent.status_code == 201, consent.text
    validation = client.post(
        "/api/evidence/run", json={"consent_id": consent.json()["consent_id"]}
    )
    assert validation.status_code == 201, validation.text
    return validation.json()


def _issue_record(client: TestClient, validation_id: str) -> dict[str, Any]:
    response = client.post("/api/records", json={"validation_id": validation_id})
    assert response.status_code == 201, response.text
    return response.json()


def test_validation_exposes_fallback_agent_log_and_llm_skip(api: ApiHarness) -> None:
    created = _run_validation(api.client, "genuine", 7)
    detail = api.client.get(f"/api/validations/{created['validation_id']}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["status"] == "verified"
    assert body["score_bp"] == 8500
    assert body["llm"] is None
    assert body["llm_skipped"] == "no_api_key"
    assert body["agent"]["mode"] == "fallback"
    assert body["agent"]["fallback_used"] is True
    assert body["agent"]["fallback_reason"] == "no_api_key"
    log = body["agent_log"]
    assert isinstance(log, list) and log
    assert [entry["name"] for entry in log[:2]] == ["list_consented_sessions", "run_rule"]
    assert log[-1]["name"] == "finalize"
    for entry in log:
        assert set(entry) == {"name", "args", "result_size", "phase", "error"}
        assert isinstance(entry["result_size"], int) and entry["result_size"] >= 0
        assert entry["phase"] == "fallback"


def test_validation_exposes_llm_advice_when_client_is_injected(api: ApiHarness) -> None:
    review = ReviewOut(
        verdict="inconsistent",
        confidence_bp=9100,
        findings=[
            LLMFinding(
                event_ids=[],
                issue="Artifacts look templated",
                severity="medium",
            )
        ],
    )
    api.app.state.llm_client = FakeClient(
        responses=[TextResponse(parsed=review, text=review.model_dump_json())]
    )
    created = _run_validation(api.client, "genuine", 7)
    assert created["status"] == "needs_review"
    assert created["score_bp"] == 7800  # 8500 - 700, advice can only escalate
    detail = api.client.get(f"/api/validations/{created['validation_id']}").json()
    assert detail["llm_skipped"] is None
    assert detail["llm"]["verdict"] == "inconsistent"
    assert detail["llm"]["confidence_bp"] == 9100
    assert detail["llm"]["forced_review"] is True
    assert detail["llm"]["findings"][0]["weight_bp"] == 700
    assert detail["llm"]["prompt_sha256"] and len(detail["llm"]["prompt_sha256"]) == 64
    assert detail["llm"]["attempts"] == 1
    assert detail["agent"]["mode"] == "fallback"


def test_summary_endpoint_returns_templates_and_localized_limitations(
    api: ApiHarness,
) -> None:
    created = _run_validation(api.client, "genuine", 7)
    record = _issue_record(api.client, created["validation_id"])
    record_id = record["record_id"]

    default = api.client.get(f"/api/summary/{record_id}")
    assert default.status_code == 200, default.text
    english = default.json()
    assert english["record_id"] == record_id
    assert english["lang"] == "en"
    assert english["limitations"] == LIMITATIONS_EN
    assert english["available"] == ["en", "hi", "mr"]
    assert "does not prove" in english["limitations"]
    assert "completed events" in english["summary"]

    hindi = api.client.get(f"/api/summary/{record_id}?lang=hi")
    assert hindi.status_code == 200
    body_hi = hindi.json()
    assert body_hi["lang"] == "hi"
    assert body_hi["limitations"] == LIMITATIONS_HI == LIMITATIONS_BY_LANG["hi"]
    assert body_hi["summary"] and body_hi["summary"] != body_hi["limitations"]

    marathi = api.client.get(f"/api/summary/{record_id}?lang=mr")
    assert marathi.status_code == 200
    body_mr = marathi.json()
    assert body_mr["lang"] == "mr"
    assert body_mr["limitations"] == LIMITATIONS_MR == LIMITATIONS_BY_LANG["mr"]
    assert body_mr["summary"] and body_mr["summary"] != body_mr["limitations"]

    _assert_error(
        api.client.get(f"/api/summary/{record_id}?lang=fr"), 422, "invalid_request"
    )
    _assert_error(
        api.client.get("/api/summary/r_missing?lang=en"), 404, "record_not_found"
    )


def test_summary_endpoint_uses_paraphrased_record_summaries(api: ApiHarness) -> None:
    english = (
        "Smita shows 6 completed data-cleaning events with 66% success. "
        "The record also covers 8 SQL events with 100% success."
    )
    hindi = "स्मिता ने ६ पूर्ण कार्य और ६६% सफलता दर्ज की। SQL में ८ कार्य हैं।"
    marathi = "स्मिताने ६ पूर्ण कार्ये आणि ६६% यश नोंदवले. SQL मध्ये ८ कार्ये आहेत."
    api.app.state.summary_client = FakeClient(
        responses=[
            TextResponse(parsed=SummaryText(text=english)),
            TextResponse(parsed=SummaryText(text=hindi)),
            TextResponse(parsed=SummaryText(text=marathi)),
        ]
    )
    created = _run_validation(api.client, "genuine", 7)
    record = _issue_record(api.client, created["validation_id"])
    # The fake client is only used for the three summary calls (no LLM call).
    assert len(api.app.state.summary_client.models.calls) == 3
    body = api.client.get(f"/api/summary/{record['record_id']}?lang=en").json()
    assert body["summary"] == english
    body = api.client.get(f"/api/summary/{record['record_id']}?lang=hi").json()
    assert body["summary"] == hindi
    assert body["limitations"] == LIMITATIONS_HI
    body = api.client.get(f"/api/summary/{record['record_id']}?lang=mr").json()
    assert body["summary"] == marathi
    assert body["limitations"] == LIMITATIONS_MR


def test_summary_endpoint_404_for_language_missing_from_record(api: ApiHarness) -> None:
    created = _run_validation(api.client, "genuine", 7)
    record = _issue_record(api.client, created["validation_id"])
    with session_scope(api.factory) as db:
        stored = db.get(Record, record["record_id"])
        assert stored is not None
        fields = dict(stored.salts_json["fields"])
        assert fields["summary_en"][2]
        assert set(fields["summary_hi|mr"][2]) == {"hi", "mr"}
        del fields["summary_hi|mr"]
        stored.salts_json = {**stored.salts_json, "fields": fields}
        from sqlalchemy.orm.attributes import flag_modified

        flag_modified(stored, "salts_json")
    response = api.client.get(f"/api/summary/{record['record_id']}?lang=hi")
    _assert_error(response, 404, "summary_not_found")
    ok = api.client.get(f"/api/summary/{record['record_id']}?lang=en")
    assert ok.status_code == 200
    assert ok.json()["available"] == ["en"]


def test_record_stores_spec_summary_fields_and_fixed_limitations(
    api: ApiHarness,
) -> None:
    created = _run_validation(api.client, "genuine", 7)
    record = _issue_record(api.client, created["validation_id"])
    with session_scope(api.factory) as db:
        stored = db.get(Record, record["record_id"])
        assert stored is not None
        fields = stored.salts_json["fields"]
        assert set(fields) == {
            "name",
            "college",
            "skills",
            "stats",
            "summary_en",
            "summary_hi|mr",
            "limitations",
        }
        assert fields["limitations"][1:] == ["limitations", LIMITATIONS_EN]
        assert isinstance(fields["summary_en"][2], str)
        assert set(fields["summary_hi|mr"][2]) == {"hi", "mr"}
        assert all(isinstance(value, str) for value in fields["summary_hi|mr"][2].values())
        template_en = fixed_template_sentence(
            build_facts_from_record(api, record["record_id"]), "en"
        )
        assert fields["summary_en"][2] == template_en


def build_facts_from_record(api: ApiHarness, record_id: str):
    """Rebuild the fact sheet from the stored validation result for comparison."""
    from sentinel.summary import build_fact_sheet

    with session_scope(api.factory) as db:
        stored = db.get(Record, record_id)
        assert stored is not None
        from sentinel.models import Validation

        validation = db.get(Validation, stored.validation_id)
        assert validation is not None and validation.result is not None
        return build_fact_sheet(validation.result["sessions"])


def test_ui_pages_and_assets_have_d5_hooks(api: ApiHarness) -> None:
    app_page = api.client.get("/app")
    assert app_page.status_code == 200
    html = app_page.text
    assert "What the agent did" in html
    assert 'id="summary-box"' in html
    assert 'id="summary-lang"' in html
    assert 'id="field-summary-en"' in html
    assert 'id="field-summary-hi"' in html
    assert "read-only tools" in html
    assert "LLM Reviewer is advice only" in html

    app_js = api.client.get("/static/app.js")
    assert app_js.status_code == 200
    assert "Evidence Agent ran" in app_js.text
    assert "/api/summary/" in app_js.text
    assert "summary_hi|mr" in app_js.text
    assert "llm_skipped" in app_js.text
    assert "LLM Reviewer advice" in app_js.text

    verify_js = api.client.get("/static/verify.js")
    assert verify_js.status_code == 200
    assert "summary_en" in verify_js.text
    assert "summary_hi|mr" in verify_js.text
    assert "हिंदी" in verify_js.text and "मराठी" in verify_js.text

    card_js = api.client.get("/static/card.js")
    assert card_js.status_code == 200
    assert "Summary (English)" in card_js.text
    assert "summary_hi|mr" in card_js.text

    review_page = api.client.get("/review")
    assert review_page.status_code == 200
    review_js = api.client.get("/static/review.js")
    assert review_js.status_code == 200
    assert "llm_skipped" in review_js.text
    assert "arrives in D5" not in review_js.text
