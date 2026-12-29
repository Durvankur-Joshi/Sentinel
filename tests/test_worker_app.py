"""Worker app (/app) hooks and result detail needed by the 6-step flow."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from sentinel.app import create_app
from sentinel.config import Settings
from sentinel.summary import LIMITATIONS_EN


def _client(tmp_path: Path, keys_dir: Path, session_factory: sessionmaker[Session]) -> TestClient:
    settings = Settings(
        _env_file=None,
        sentinel_db=str(tmp_path / "worker.db"),
        sentinel_keys_dir=str(keys_dir),
        gemini_api_key="",
    )
    return TestClient(create_app(settings=settings, session_factory=session_factory))


def test_worker_app_has_stepper_sections_states_and_url_sync(
    tmp_path: Path, keys_dir: Path, session_factory: sessionmaker[Session]
) -> None:
    with _client(tmp_path, keys_dir, session_factory) as client:
        page = client.get("/app")
        assert page.status_code == 200
        html = page.text
        for label in (
            "Choose data",
            "Consent",
            "Check",
            "Result",
            "Issue and share",
            "Compare with resume",
            "Load demo scenarios",
            "Use sample resume",
            "processed in memory",
        ):
            assert label in html
        for node_id in (
            "step-data",
            "step-consent",
            "step-check",
            "step-result",
            "step-share",
            "result-banner",
            "result-limitations",
            "share-limitations",
            "persona-cards",
            "session-list",
            "agent-log",
            "summary-box",
            "share-card",
            "step-claims",
            "claim-file",
            "claim-text",
            "sample-resume",
            "use-sample-resume",
            "check-claims",
            "claim-result",
            "claim-privacy",
        ):
            assert f'id="{node_id}"' in html, node_id
        script = client.get("/static/app.js")
        assert script.status_code == 200
        js = script.text
        for hook in (
            "/api/demo/personas",
            "/api/demo/seed",
            "/api/demo/ingest/",
            "/api/consents",
            "/api/evidence/run",
            "/api/validations/",
            "/api/records",
            "/api/presentations",
            "/api/summary/",
            "/api/claims/check",
            "/api/claims/samples",
            "Partly supported",
            "Not covered by Sentinel's logs",
            "No evidence in these logs",
            "Backed by verified work",
            "Sent to a human reviewer",
            "Not enough trustworthy evidence",
            "Logs failed integrity checks",
            "replaceState",
            'params.set("validation"',
            "setInterval",
        ):
            assert hook in js, hook


def test_validation_detail_exposes_limitations_for_result_and_share(
    tmp_path: Path, keys_dir: Path, session_factory: sessionmaker[Session]
) -> None:
    with _client(tmp_path, keys_dir, session_factory) as client:
        ingested = client.post("/api/demo/ingest/genuine", json={"seed": 7})
        assert ingested.status_code == 201, ingested.text
        user_id = ingested.json()["user_id"]
        sessions = client.get(f"/api/users/{user_id}/sessions").json()["sessions"]
        consent = client.post(
            "/api/consents",
            json={
                "user_id": user_id,
                "session_ids": [item["session_id"] for item in sessions],
                "purpose": "Worker app test",
                "ttl_days": 7,
            },
        )
        assert consent.status_code == 201, consent.text
        run = client.post(
            "/api/evidence/run", json={"consent_id": consent.json()["consent_id"]}
        )
        assert run.status_code == 201, run.text
        detail = client.get(f"/api/validations/{run.json()['validation_id']}")
        assert detail.status_code == 200
        body = detail.json()
        assert body["status"] == "verified"
        assert body["limitations"] == LIMITATIONS_EN
        assert body["findings"] and all(
            finding["explanation"] and finding["evidence_refs"] for finding in body["findings"]
        )
        assert body["sessions"] and body["sessions"][0]["events"]
