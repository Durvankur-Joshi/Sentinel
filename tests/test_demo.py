"""Tests for demo seeding, persona list and config endpoints (spec sections 4-5)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from sentinel.app import create_app
from sentinel.config import RINGS_SIM_KEY_FILE, Settings
from sentinel.db import session_scope
from sentinel.demo import (
    PERSONA_SCENARIOS,
    persona_catalog,
    seed_demo,
)
from sentinel.demo import main as demo_main
from sentinel.generator.mock_signer import MockRingsSigner
from sentinel.generator.personas import PERSONAS
from sentinel.keys import load_private_key
from sentinel.models import Consent, Event, Record, ReviewItem, Validation
from sentinel.models import LogBatch as LogBatchRow


def _settings(tmp_path: Path, keys_dir: Path, *, demo_mode: bool = False) -> Settings:
    return Settings(
        _env_file=None,
        sentinel_db=str(tmp_path / "demo.db"),
        sentinel_keys_dir=str(keys_dir),
        gemini_api_key="",
        sentinel_demo_mode=demo_mode,
    )


def _seed(db: Session, settings: Settings, keys_dir: Path) -> dict:
    signer = MockRingsSigner.from_key_file(keys_dir / RINGS_SIM_KEY_FILE)
    return seed_demo(
        db,
        settings=settings,
        signer=signer,
        issuer_key=load_private_key(settings.issuer_key_path),
        holder_key=load_private_key(settings.holder_key_path),
    )


def test_persona_catalog_covers_all_generator_personas() -> None:
    catalog = persona_catalog()
    assert [entry["id"] for entry in catalog] == list(PERSONAS)
    for entry in catalog:
        assert entry["title"]
        assert entry["description"].endswith(".")
        assert set(entry) == {"id", "title", "description"}
    # Returned dicts are copies: mutating them must not change the catalogue.
    catalog[0]["id"] = "mutated"
    assert PERSONA_SCENARIOS[0]["id"] == "genuine"


def test_seed_demo_creates_four_scenarios_with_expected_statuses(
    tmp_path: Path, keys_dir: Path, session_factory: sessionmaker[Session]
) -> None:
    settings = _settings(tmp_path, keys_dir)
    with session_scope(session_factory) as db:
        result = _seed(db, settings, keys_dir)

    by_name = {item["scenario"]: item for item in result["scenarios"]}
    assert list(by_name) == ["genuine", "padded", "scripted_fake", "unverifiable"]
    assert by_name["genuine"]["status"] == "verified"
    assert by_name["genuine"]["record_id"].startswith("r_")
    assert by_name["genuine"]["record_hash"]
    assert by_name["padded"]["status"] == "needs_review"
    assert by_name["padded"]["review_item_id"].startswith("ri_")
    assert by_name["scripted_fake"]["status"] == "flagged"
    assert by_name["unverifiable"]["status"] == "unverifiable"
    assert by_name["unverifiable"]["failed_checks"] == ["batch_signature"]
    # Unverifiable batch is stored without events so it can never be validated.
    assert result["created"] == {"ingested": 4, "consents": 3, "validations": 3, "records": 1}

    with session_scope(session_factory) as db:
        tampered = db.get(LogBatchRow, by_name["unverifiable"]["batch_id"])
        assert tampered is not None and tampered.verified is False
        assert (
            db.scalar(select(func.count()).select_from(Event).where(Event.batch_id == tampered.id))
            == 0
        )
        review = db.get(ReviewItem, by_name["padded"]["review_item_id"])
        assert review is not None and review.state == "pending"
        record = db.get(Record, by_name["genuine"]["record_id"])
        assert record is not None and record.record_hash == by_name["genuine"]["record_hash"]


def test_seed_demo_is_idempotent(
    tmp_path: Path, keys_dir: Path, session_factory: sessionmaker[Session]
) -> None:
    settings = _settings(tmp_path, keys_dir)
    with session_scope(session_factory) as db:
        first = _seed(db, settings, keys_dir)
    with session_scope(session_factory) as db:
        second = _seed(db, settings, keys_dir)
    assert first["scenarios"] == second["scenarios"]
    assert second["created"] == {
        "ingested": 0,
        "consents": 0,
        "validations": 0,
        "records": 0,
    }
    with session_scope(session_factory) as db:
        assert db.scalar(select(func.count()).select_from(LogBatchRow)) == 4
        assert db.scalar(select(func.count()).select_from(Consent)) == 3
        assert db.scalar(select(func.count()).select_from(Validation)) == 3
        assert db.scalar(select(func.count()).select_from(Record)) == 1
        assert db.scalar(select(func.count()).select_from(ReviewItem)) == 1


def test_demo_endpoints_demo_mode_guard_and_payloads(
    tmp_path: Path, keys_dir: Path, session_factory: sessionmaker[Session]
) -> None:
    off_settings = _settings(tmp_path, keys_dir, demo_mode=False)
    off_app = create_app(settings=off_settings, session_factory=session_factory)
    with TestClient(off_app) as client:
        personas = client.get("/api/demo/personas")
        assert personas.status_code == 200
        assert [item["id"] for item in personas.json()["personas"]] == list(PERSONAS)
        config = client.get("/api/config/demo")
        assert config.status_code == 200
        config_body = config.json()
        assert config_body["demo_mode"] is False
        assert set(config_body["chain"]) == {"chainId", "rpcUrl", "registry", "explorer"}
        refused = client.post("/api/demo/seed")
        assert refused.status_code == 403
        assert refused.json()["error"]["code"] == "demo_mode_disabled"

    on_settings = _settings(tmp_path, keys_dir, demo_mode=True)
    on_app = create_app(settings=on_settings, session_factory=session_factory)
    with TestClient(on_app) as client:
        assert client.get("/api/config/demo").json()["demo_mode"] is True
        seeded = client.post("/api/demo/seed")
        assert seeded.status_code == 200, seeded.text
        body = seeded.json()
        assert body["demo_mode"] is True
        statuses = {item["scenario"]: item["status"] for item in body["scenarios"]}
        assert statuses == {
            "genuine": "verified",
            "padded": "needs_review",
            "scripted_fake": "flagged",
            "unverifiable": "unverifiable",
        }
        again = client.post("/api/demo/seed")
        assert again.status_code == 200
        assert again.json()["created"]["ingested"] == 0
        # The seeded padded case is what /review shows as pending.
        queue = client.get("/api/review/queue?state=pending")
        assert queue.status_code == 200
        assert any(
            item["validation_id"] == next(
                s["validation_id"] for s in body["scenarios"] if s["scenario"] == "padded"
            )
            for item in queue.json()["items"]
        )
        assert json.loads(seeded.text)["scenarios"][0]["record_id"]
    assert on_settings.sentinel_demo_mode is True


def test_demo_cli_seed_command_is_idempotent(
    tmp_path: Path,
    keys_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    settings = _settings(tmp_path, keys_dir)
    monkeypatch.setattr("sentinel.demo.get_settings", lambda: settings)
    assert demo_main(["seed"]) == 0
    first = capsys.readouterr().out
    assert "seeded demo scenarios: ingested=4" in first
    assert "padded: status=needs_review" in first
    assert demo_main(["seed"]) == 0
    second = capsys.readouterr().out
    assert "seeded demo scenarios: ingested=0 consents=0 validations=0 records=0" in second
    with pytest.raises(SystemExit):
        demo_main([])
