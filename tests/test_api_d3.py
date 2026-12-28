"""API tests for the D3 surface: records, revocation, presentations, QR, pages."""

from __future__ import annotations

import copy
from collections.abc import Iterator
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from sentinel.app import create_app
from sentinel.config import HOLDER_KEY_FILE, ISSUER_KEY_FILE, Settings
from sentinel.crypto import kid_of
from sentinel.db import session_scope
from sentinel.keys import init_keys, load_private_key
from sentinel.verifier import verify_presentation

RULES_VERSION = "2026.12-a-test"


class ApiHarness(NamedTuple):
    client: TestClient
    settings: Settings
    factory: sessionmaker[Session]
    app: FastAPI
    keys_dir: Path


def _settings(tmp_path: Path, keys_dir: Path, name: str = "api_d3") -> Settings:
    return Settings(
        _env_file=None,
        sentinel_db=str(tmp_path / f"{name}.db"),
        sentinel_keys_dir=str(keys_dir),
        rules_version=RULES_VERSION,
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
            client=client,
            settings=settings,
            factory=session_factory,
            app=app,
            keys_dir=keys_dir,
        )


def _assert_error(response: Any, status: int, code: str) -> dict[str, str]:
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message"}
    assert body["error"]["code"] == code
    assert isinstance(body["error"]["message"], str) and body["error"]["message"]
    return body["error"]


def _run_validation(client: TestClient, persona: str = "genuine", seed: int = 7) -> dict[str, Any]:
    ingested = client.post(f"/api/demo/ingest/{persona}", json={"seed": seed})
    assert ingested.status_code == 201, ingested.text
    user_id = ingested.json()["user_id"]
    sessions = client.get(f"/api/users/{user_id}/sessions").json()["sessions"]
    session_ids = [item["session_id"] for item in sessions]
    consent = client.post(
        "/api/consents",
        json={
            "user_id": user_id,
            "session_ids": session_ids,
            "purpose": "D3 API test",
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


def _issuer_keys(client: TestClient) -> dict[str, dict[str, Any]]:
    document = client.get("/.well-known/issuer.json")
    assert document.status_code == 200
    return {entry["kid"]: entry["jwk"] for entry in document.json()["keys"]}


def test_full_record_presentation_verify_revoke_flow(api: ApiHarness) -> None:
    validation = _run_validation(api.client)
    assert validation["status"] == "verified"
    record = _issue_record(api.client, validation["validation_id"])
    assert record["record_id"].startswith("r_")
    assert record["validation_id"] == validation["validation_id"]
    assert record["status"] == "valid"
    assert record["hideable_fields"] == [
        "college",
        "limitations",
        "name",
        "skills",
        "stats",
        "summary_en",
        "summary_hi|mr",
    ]
    assert len(record["record_hash"]) == 64
    assert record["anchor"] == {
        "tx": None,
        "chain_id": None,
        "block": None,
        "anchored_at": None,
    }

    # Metadata endpoint never leaks salts or the signature; salts stay server-side.
    fetched = api.client.get(f"/api/records/{record['record_id']}")
    assert fetched.status_code == 200
    assert fetched.json() == record
    with session_scope(api.factory) as db:
        from sentinel.models import Record

        stored = db.get(Record, record["record_id"])
        assert stored is not None
        name_salt = stored.salts_json["fields"]["name"][0]
    assert name_salt not in fetched.text

    # Holder creates a selective presentation: reveal only skills.
    created = api.client.post(
        "/api/presentations",
        json={
            "record_id": record["record_id"],
            "fields": ["skills", "skills"],
            "audience": " employer:acme-demo ",
            "ttl_minutes": 60,
        },
    )
    assert created.status_code == 201, created.text
    meta = created.json()
    assert set(meta) == {
        "presentation_id",
        "record_id",
        "audience",
        "fields",
        "expires_at",
        "verify_path",
    }
    assert meta["record_id"] == record["record_id"]
    assert meta["audience"] == "employer:acme-demo"
    assert meta["fields"] == ["skills"]
    assert meta["verify_path"] == f"/v/{meta['presentation_id']}"

    # Public presentation JSON matches spec 8.3 and hides the other four fields.
    public = api.client.get(f"/api/presentations/{meta['presentation_id']}")
    assert public.status_code == 200
    body = public.json()
    assert set(body) == {"record", "disclosures", "binding"}
    assert [item[1] for item in body["disclosures"]] == ["skills"]
    assert body["record"]["payload"]["record_id"] == record["record_id"]
    assert name_salt not in public.text
    assert "Smita" not in public.text
    assert body["binding"]["aud"] == "employer:acme-demo"

    issuer_keys = _issuer_keys(api.client)
    revocations = api.client.get("/api/revocations").json()
    assert revocations == {"count": 0, "revocations": []}
    report = verify_presentation(
        body,
        issuer_keys=issuer_keys,
        revoked_record_ids={row["record_id"] for row in revocations["revocations"]},
    )
    assert report.valid is True
    assert set(report.revealed) == {"skills"}
    assert report.hidden_digest_count == 10
    assert report.audience == "employer:acme-demo"

    # Edited copy fails.
    tampered = copy.deepcopy(body)
    tampered["disclosures"][0][2][0]["level"] = 9
    tampered_report = verify_presentation(
        tampered, issuer_keys=issuer_keys, revoked_record_ids=set()
    )
    assert tampered_report.valid is False
    assert not next(s for s in tampered_report.steps if s.name == "disclosures").ok

    # Revoke: existing presentations stop verifying.
    revoked = api.client.post(
        f"/api/records/{record['record_id']}/revoke",
        json={"reason": "shared by mistake", "revoke_tx": "0xdeadbeef"},
    )
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["record_id"] == record["record_id"]
    assert revoked.json()["reason"] == "shared by mistake"
    assert revoked.json()["revoke_tx"] == "0xdeadbeef"
    assert api.client.get(f"/api/records/{record['record_id']}").json()["status"] == "revoked"

    listed = api.client.get("/api/revocations").json()
    assert listed["count"] == 1
    revoked_report = verify_presentation(
        body,
        issuer_keys=issuer_keys,
        revoked_record_ids={row["record_id"] for row in listed["revocations"]},
    )
    assert revoked_report.valid is False
    assert not next(s for s in revoked_report.steps if s.name == "revocation").ok

    # A revoked record cannot sign new presentations.
    again = api.client.post(
        "/api/presentations",
        json={
            "record_id": record["record_id"],
            "fields": ["skills"],
            "audience": "employer:other",
            "ttl_minutes": 60,
        },
    )
    _assert_error(again, 409, "record_revoked")


def test_record_issuing_refuses_unverified_and_missing_validations(api: ApiHarness) -> None:
    padded = _run_validation(api.client, "padded", 7)
    assert padded["status"] == "needs_review"
    _assert_error(
        api.client.post("/api/records", json={"validation_id": padded["validation_id"]}),
        409,
        "not_verified",
    )
    flagged = _run_validation(api.client, "scripted_fake", 7)
    assert flagged["status"] == "flagged"
    _assert_error(
        api.client.post("/api/records", json={"validation_id": flagged["validation_id"]}),
        409,
        "not_verified",
    )
    _assert_error(
        api.client.post("/api/records", json={"validation_id": "v_missing"}),
        404,
        "validation_not_found",
    )
    _assert_error(api.client.post("/api/records", json={}), 422, "invalid_request")
    _assert_error(
        api.client.post("/api/records", json={"validation_id": 5}),
        422,
        "invalid_request",
    )
    _assert_error(api.client.get("/api/records/r_missing"), 404, "record_not_found")


def test_record_can_be_issued_after_review_approval(api: ApiHarness) -> None:
    padded = _run_validation(api.client, "padded", 7)
    queue = api.client.get("/api/review/queue?state=pending").json()
    item = next(
        row for row in queue["items"] if row["validation_id"] == padded["validation_id"]
    )
    decision = api.client.post(
        f"/api/review/{item['item_id']}/decision",
        json={"decision": "approve", "note": "checked manually"},
    )
    assert decision.status_code == 200, decision.text
    record = _issue_record(api.client, padded["validation_id"])
    assert record["status"] == "valid"


def test_revocation_errors_and_validation(api: ApiHarness) -> None:
    validation = _run_validation(api.client)
    record = _issue_record(api.client, validation["validation_id"])
    url = f"/api/records/{record['record_id']}/revoke"

    _assert_error(api.client.post(url, json={"reason": ""}), 422, "reason_required")
    _assert_error(api.client.post(url, json={"reason": "   "}), 422, "reason_required")
    _assert_error(
        api.client.post(url, json={"reason": "x", "revoke_tx": " "}),
        422,
        "invalid_revoke_tx",
    )
    _assert_error(api.client.post(url, json={}), 422, "invalid_request")
    _assert_error(
        api.client.post("/api/records/r_missing/revoke", json={"reason": "x"}),
        404,
        "record_not_found",
    )
    first = api.client.post(url, json={"reason": "first"})
    assert first.status_code == 200
    _assert_error(api.client.post(url, json={"reason": "again"}), 409, "already_revoked")


def test_presentation_errors_and_qr_svg(api: ApiHarness) -> None:
    validation = _run_validation(api.client)
    record = _issue_record(api.client, validation["validation_id"])
    base = {
        "record_id": record["record_id"],
        "fields": ["name"],
        "audience": "employer:x",
        "ttl_minutes": 30,
    }
    _assert_error(
        api.client.post("/api/presentations", json={**base, "record_id": "r_missing"}),
        404,
        "record_not_found",
    )
    _assert_error(
        api.client.post("/api/presentations", json={**base, "fields": ["secret"]}),
        422,
        "unknown_field",
    )
    _assert_error(
        api.client.post("/api/presentations", json={**base, "fields": []}),
        422,
        "unknown_field",
    )
    _assert_error(
        api.client.post("/api/presentations", json={**base, "audience": "  "}),
        422,
        "invalid_audience",
    )
    _assert_error(
        api.client.post("/api/presentations", json={**base, "ttl_minutes": 0}),
        422,
        "invalid_ttl",
    )
    _assert_error(
        api.client.post("/api/presentations", json={**base, "ttl_minutes": 10081}),
        422,
        "invalid_ttl",
    )
    _assert_error(
        api.client.post(
            "/api/presentations", json={**base, "ttl_minutes": True}
        ),
        422,
        "invalid_request",
    )
    _assert_error(
        api.client.post("/api/presentations", json={"record_id": record["record_id"]}),
        422,
        "invalid_request",
    )

    created = api.client.post("/api/presentations", json=base)
    assert created.status_code == 201
    presentation_id = created.json()["presentation_id"]

    qr = api.client.get(f"/api/presentations/{presentation_id}/qr")
    assert qr.status_code == 200
    assert qr.headers["content-type"].startswith("image/svg+xml")
    assert "<svg" in qr.text and len(qr.content) > 200

    _assert_error(
        api.client.get("/api/presentations/p_missing"), 404, "presentation_not_found"
    )
    _assert_error(
        api.client.get("/api/presentations/p_missing/qr"), 404, "presentation_not_found"
    )


def test_issuer_document_pages_and_static_assets(api: ApiHarness) -> None:
    document = api.client.get("/.well-known/issuer.json")
    assert document.status_code == 200
    body = document.json()
    issuer_key = load_private_key(api.keys_dir / ISSUER_KEY_FILE)
    assert body["issuer"] == "sentinel-demo"
    assert len(body["keys"]) == 1
    assert body["keys"][0]["kid"] == kid_of(issuer_key.public_key())
    assert set(body["keys"][0]["jwk"]) == {"kty", "crv", "x", "y"}
    assert body["keys"][0]["jwk"]["crv"] == "P-256"

    app_page = api.client.get("/app")
    assert app_page.status_code == 200
    assert "/static/app.js" in app_page.text
    assert "/static/card.js" in app_page.text
    assert "html-to-image@1.11.11" in app_page.text
    verify_page = api.client.get("/v/p_whatever")
    assert verify_page.status_code == 200
    assert "/static/verify.js" in verify_page.text
    assert "/static/canon.js" in verify_page.text

    for asset in ("canon.js", "verify.js", "app.js", "card.js", "style.css"):
        response = api.client.get(f"/static/{asset}")
        assert response.status_code == 200, asset


def test_missing_issuer_or_holder_key_returns_503(
    tmp_path: Path, session_factory: sessionmaker[Session]
) -> None:
    empty_keys = tmp_path / "empty_keys"
    empty_keys.mkdir()
    settings = _settings(tmp_path, empty_keys, name="nokeys_d3")
    app = create_app(settings=settings, session_factory=session_factory)
    with TestClient(app) as client:
        _assert_error(
            client.post("/api/records", json={"validation_id": "v_x"}),
            503,
            "keys_unavailable",
        )
        _assert_error(client.get("/.well-known/issuer.json"), 503, "keys_unavailable")
        _assert_error(
            client.post(
                "/api/presentations",
                json={
                    "record_id": "r_x",
                    "fields": ["name"],
                    "audience": "a",
                    "ttl_minutes": 5,
                },
            ),
            503,
            "keys_unavailable",
        )
        # Pages and public reads still work without keys.
        assert client.get("/app").status_code == 200
        assert client.get("/v/p_x").status_code == 200
        assert client.get("/api/revocations").json() == {"count": 0, "revocations": []}
    assert not any(empty_keys.iterdir())


def test_keys_init_creates_holder_key_alongside_existing(
    api: ApiHarness, tmp_path: Path
) -> None:
    keys_dir = tmp_path / "fresh"
    init_keys(keys_dir)
    assert (keys_dir / ISSUER_KEY_FILE).exists()
    assert (keys_dir / HOLDER_KEY_FILE).exists()
