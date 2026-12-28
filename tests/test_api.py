"""API tests for the D2 surface: ingest, consent, validation, review, pages."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from sentinel.app import create_app
from sentinel.config import Settings
from sentinel.db import session_scope
from sentinel.generator import generate_batch
from sentinel.generator.mock_signer import MockRingsSigner
from sentinel.models import Consent, Event, ReviewItem, User, Validation
from sentinel.sources.synthetic import synthetic_profile

RULES_VERSION = "2026.12-a-test"


class ApiHarness(NamedTuple):
    client: TestClient
    settings: Settings
    factory: sessionmaker[Session]
    app: FastAPI


def _settings(tmp_path: Path, keys_dir: Path, name: str = "api") -> Settings:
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
        yield ApiHarness(client=client, settings=settings, factory=session_factory, app=app)


def _ingest(client: TestClient, persona: str, seed: int | None = None) -> Any:
    if seed is None:
        return client.post(f"/api/demo/ingest/{persona}")
    return client.post(f"/api/demo/ingest/{persona}", json={"seed": seed})


def _sessions(client: TestClient, user_id: str) -> list[dict[str, Any]]:
    response = client.get(f"/api/users/{user_id}/sessions")
    assert response.status_code == 200, response.text
    return response.json()["sessions"]


def _consent(
    client: TestClient,
    user_id: str,
    session_ids: list[str] | None = None,
    *,
    purpose: str = "Validate for a review",
    ttl_days: int = 7,
) -> Any:
    if session_ids is None:
        session_ids = [item["session_id"] for item in _sessions(client, user_id)]
    return client.post(
        "/api/consents",
        json={
            "user_id": user_id,
            "session_ids": session_ids,
            "purpose": purpose,
            "ttl_days": ttl_days,
        },
    )


def _run(client: TestClient, consent_id: str) -> Any:
    return client.post("/api/evidence/run", json={"consent_id": consent_id})


def _assert_error(response: Any, status: int, code: str) -> dict[str, str]:
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message"}
    assert body["error"]["code"] == code
    assert isinstance(body["error"]["message"], str) and body["error"]["message"]
    return body["error"]


# --------------------------------------------------------------------------- ingest


def test_ingest_picks_the_lowest_unused_seed_and_rejects_duplicates(api: ApiHarness) -> None:
    first = _ingest(api.client, "genuine")
    assert first.status_code == 201, first.text
    first_body = first.json()
    assert first_body["seed"] == 0
    assert first_body["status"] == "verified"
    assert first_body["event_count"] > 0
    assert first_body["user_id"] == "u_demo_genuine"
    assert first_body["stored"] is True
    assert first_body["checks"] and all(check["ok"] for check in first_body["checks"])

    second = _ingest(api.client, "genuine")
    assert second.status_code == 201
    assert second.json()["seed"] == 1
    assert second.json()["batch_id"] != first_body["batch_id"]

    # Empty body object behaves like no body: next unused seed.
    third = api.client.post("/api/demo/ingest/genuine", json={})
    assert third.status_code == 201
    assert third.json()["seed"] == 2

    # Explicit seeds are allowed and the same seed again is a conflict.
    explicit = _ingest(api.client, "genuine", seed=9)
    assert explicit.status_code == 201
    assert explicit.json()["seed"] == 9
    duplicate = _ingest(api.client, "genuine", seed=9)
    error = _assert_error(duplicate, 409, "duplicate_batch")
    assert "b_" in error["message"]

    # Seed 0 is taken, seed 3 is the lowest gap.
    gap = _ingest(api.client, "genuine")
    assert gap.status_code == 201
    assert gap.json()["seed"] == 3

    # Another persona has its own seed counter starting at 0.
    other = _ingest(api.client, "padded")
    assert other.status_code == 201
    assert other.json()["seed"] == 0
    assert other.json()["batch_id"] != first_body["batch_id"]


def test_ingest_all_three_personas_into_one_database_without_collisions(
    api: ApiHarness,
) -> None:
    bodies = {}
    for persona in ("genuine", "padded", "scripted_fake"):
        response = _ingest(api.client, persona)
        assert response.status_code == 201, response.text
        bodies[persona] = response.json()
    assert len({body["batch_id"] for body in bodies.values()}) == 3
    with session_scope(api.factory) as db:
        event_ids = db.scalars(select(Event.id)).all()
        assert len(event_ids) == len(set(event_ids))
        assert len(event_ids) == sum(body["event_count"] for body in bodies.values())
        assert db.scalar(select(func.count()).select_from(User)) == 3
    for persona in ("genuine", "padded", "scripted_fake"):
        sessions = _sessions(api.client, f"u_demo_{persona}")
        assert sessions
        assert {item["batch_id"] for item in sessions} == {bodies[persona]["batch_id"]}
        assert sum(item["events"] for item in sessions) == bodies[persona]["event_count"]
    assert len({len(_sessions(api.client, f"u_demo_{p}")) for p in bodies}) == 3


def test_ingest_unknown_persona_and_invalid_bodies(api: ApiHarness) -> None:
    _assert_error(_ingest(api.client, "influencer"), 404, "unknown_persona")
    _assert_error(
        api.client.post("/api/demo/ingest/genuine", json={"seed": -1}), 422, "invalid_request"
    )
    _assert_error(
        api.client.post("/api/demo/ingest/genuine", json={"seed": "zero"}), 422, "invalid_request"
    )
    _assert_error(
        api.client.post("/api/demo/ingest/genuine", json={"seed": True}), 422, "invalid_request"
    )
    _assert_error(
        api.client.post("/api/demo/ingest/genuine", json={"seed": 1, "extra": 2}),
        422,
        "invalid_request",
    )
    # Nothing was stored by the rejected calls.
    with session_scope(api.factory) as db:
        assert db.scalar(select(func.count()).select_from(Event)) == 0


# --------------------------------------------------------------------------- sessions / consent


def test_user_sessions_endpoint_returns_sorted_summaries_with_features(
    api: ApiHarness, signer: MockRingsSigner
) -> None:
    issued = _ingest(api.client, "genuine").json()
    batch = generate_batch("genuine", 0, signer)
    assert batch["batch_id"] == issued["batch_id"]
    expected_session_ids = {event["session_id"] for event in batch["events"]}

    response = api.client.get("/api/users/u_demo_genuine/sessions")
    assert response.status_code == 200
    body = response.json()
    assert body["user_id"] == "u_demo_genuine"
    assert body["display_name"] == synthetic_profile("genuine")["display_name"] == "Meera Synthetic"
    sessions = body["sessions"]
    assert len(sessions) == len(expected_session_ids) >= 1
    assert {item["session_id"] for item in sessions} == expected_session_ids
    assert sum(item["events"] for item in sessions) == issued["event_count"]
    assert [item["start"] for item in sessions] == sorted(item["start"] for item in sessions)
    assert len({item["session_id"] for item in sessions}) == len(sessions)

    keys = {
        "session_id",
        "batch_id",
        "start",
        "end",
        "span_s",
        "events",
        "completed",
        "success",
        "success_bp",
        "idle_s",
        "idle_share_bp",
        "overlap_s",
        "overlap_share_bp",
        "d1",
        "d1_share_bp",
        "work_s",
        "max_difficulty",
        "artifacts",
        "skills",
    }
    for item in sessions:
        assert set(item) == keys
        assert item["batch_id"] == issued["batch_id"]
        assert item["events"] >= 1
        assert 0 <= item["success_bp"] <= 10000
        assert 0 <= item["idle_share_bp"] <= 10000
        assert 0 <= item["overlap_share_bp"] <= 10000
        assert 0 <= item["d1_share_bp"] <= 10000
        assert isinstance(item["skills"], list)
        for name in keys:
            if name not in {"session_id", "batch_id", "start", "end", "skills"}:
                assert isinstance(item[name], int)

    _assert_error(api.client.get("/api/users/u_nobody/sessions"), 404, "unknown_user")


def test_consent_capture_happy_path_and_errors(api: ApiHarness) -> None:
    _ingest(api.client, "genuine")
    sessions = _sessions(api.client, "u_demo_genuine")
    chosen = [sessions[1]["session_id"], sessions[0]["session_id"], sessions[1]["session_id"]]

    response = _consent(
        api.client,
        "u_demo_genuine",
        chosen,
        purpose="  Internship validation  ",
        ttl_days=14,
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == {
        "consent_id",
        "user_id",
        "session_ids",
        "purpose",
        "created_at",
        "expires_at",
        "revoked",
    }
    assert body["consent_id"].startswith("c_") and len(body["consent_id"]) == 14
    assert body["user_id"] == "u_demo_genuine"
    # Deduped, caller order preserved.
    assert body["session_ids"] == [sessions[1]["session_id"], sessions[0]["session_id"]]
    assert body["purpose"] == "Internship validation"
    assert body["created_at"].endswith("Z") and body["expires_at"].endswith("Z")
    assert body["revoked"] is False

    _assert_error(
        _consent(api.client, "u_nobody", [sessions[0]["session_id"]]), 404, "unknown_user"
    )
    _assert_error(
        _consent(api.client, "u_demo_genuine", ["s_missing"]), 422, "unknown_session"
    )
    _assert_error(_consent(api.client, "u_demo_genuine", []), 422, "invalid_consent")
    _assert_error(
        _consent(api.client, "u_demo_genuine", purpose="   "), 422, "invalid_consent"
    )
    _assert_error(
        _consent(api.client, "u_demo_genuine", purpose="p" * 501), 422, "invalid_consent"
    )
    _assert_error(_consent(api.client, "u_demo_genuine", ttl_days=0), 422, "invalid_consent")
    _assert_error(_consent(api.client, "u_demo_genuine", ttl_days=366), 422, "invalid_consent")
    # Type errors are rejected by request validation.
    _assert_error(_consent(api.client, "u_demo_genuine", ttl_days=True), 422, "invalid_request")
    _assert_error(
        api.client.post(
            "/api/consents",
            json={
                "user_id": "u_demo_genuine",
                "session_ids": [sessions[0]["session_id"]],
                "purpose": "Missing ttl",
            },
        ),
        422,
        "invalid_request",
    )
    # Another user's session cannot be consented to.
    _ingest(api.client, "padded")
    padded_session = _sessions(api.client, "u_demo_padded")[0]["session_id"]
    _assert_error(
        _consent(api.client, "u_demo_genuine", [padded_session]), 422, "unknown_session"
    )


# --------------------------------------------------------------------------- evidence run / detail


def test_evidence_run_for_all_three_personas(api: ApiHarness) -> None:
    expected = {
        "genuine": ("verified", 8500, None),
        "padded": ("needs_review", 4000, "ri_"),
        "scripted_fake": ("flagged", 0, None),
    }
    created: dict[str, dict[str, Any]] = {}
    for persona, (status, score_bp, item_prefix) in expected.items():
        assert _ingest(api.client, persona).status_code == 201
        consent = _consent(api.client, f"u_demo_{persona}").json()
        response = _run(api.client, consent["consent_id"])
        assert response.status_code == 201, response.text
        body = response.json()
        assert set(body) == {
            "validation_id",
            "consent_id",
            "status",
            "routed_status",
            "score_bp",
            "reviewed",
            "review_item_id",
        }
        assert body["validation_id"].startswith("v_") and len(body["validation_id"]) == 14
        assert body["consent_id"] == consent["consent_id"]
        assert body["status"] == body["routed_status"] == status
        assert body["score_bp"] == score_bp
        assert body["reviewed"] is False
        if item_prefix is None:
            assert body["review_item_id"] is None
        else:
            assert body["review_item_id"].startswith(item_prefix)
        created[persona] = body

    # The padded case is in the pending queue; the others never enter it.
    queue = api.client.get("/api/review/queue").json()
    assert queue["state"] == "pending"
    assert queue["reviewer"] == "demo-reviewer"
    assert queue["count"] == 1
    assert queue["items"][0]["item_id"] == created["padded"]["review_item_id"]
    assert queue["items"][0]["validation_id"] == created["padded"]["validation_id"]
    assert queue["items"][0]["score_bp"] == 4000
    assert queue["items"][0]["user_id"] == "u_demo_padded"
    assert queue["items"][0]["display_name"] == "Rohan Placeholder"
    assert queue["items"][0]["findings"] == [
        {"rule_id": "R6", "severity": "high", "weight_bp": 4000},
        {"rule_id": "R4", "severity": "medium", "weight_bp": 2000},
    ]
    assert isinstance(queue["items"][0]["age_seconds"], int)
    assert queue["items"][0]["age_seconds"] >= 0

    # Detail for the padded case exposes everything the review console needs.
    padded_id = created["padded"]["validation_id"]
    detail = api.client.get(f"/api/validations/{padded_id}")
    assert detail.status_code == 200
    payload = detail.json()
    assert payload["validation_id"] == padded_id
    assert payload["consent_id"] == created["padded"]["consent_id"]
    assert payload["user_id"] == "u_demo_padded"
    assert payload["display_name"] == "Rohan Placeholder"
    assert payload["status"] == payload["routed_status"] == "needs_review"
    assert payload["score_bp"] == 4000
    assert payload["score"]["score_bp"] == 4000
    assert payload["score"]["total_deduction_bp"] == 6000
    assert payload["rules_version"] == RULES_VERSION
    assert payload["llm_used"] is False
    assert payload["created_at"].endswith("Z")
    assert payload["route_reasons"] and "single" in " ".join(payload["route_reasons"])
    assert payload["reviewed"] is False
    assert payload["review"] is None
    assert payload["llm"] is None
    assert payload["llm_skipped"] == "no_api_key"
    assert payload["agent_log"]
    assert payload["agent"]["mode"] == "fallback"
    assert payload["review_item"]["item_id"] == created["padded"]["review_item_id"]
    assert payload["review_item"]["state"] == "pending"
    assert payload["review_item"]["note"] is None
    # Detail keeps rule order (R4 then R6); the queue card sorts heaviest first.
    assert [finding["rule_id"] for finding in payload["findings"]] == ["R4", "R6"]
    for finding in payload["findings"]:
        assert set(finding) == {
            "rule_id",
            "severity",
            "weight_bp",
            "explanation",
            "evidence_refs",
            "title",
        }
        assert finding["title"]
        assert finding["evidence_refs"]
    by_rule = {finding["rule_id"]: finding for finding in payload["findings"]}
    assert by_rule["R6"]["title"] == "Copied work"
    assert by_rule["R4"]["title"]
    assert by_rule["R6"]["weight_bp"] == 4000
    assert by_rule["R4"]["weight_bp"] == 2000
    assert [rule["rule_id"] for rule in payload["rules"]] == [
        "R1",
        "R2",
        "R3",
        "R4",
        "R5",
        "R6",
        "R7",
        "R8",
    ]
    assert len(payload["sessions"]) == queue["items"][0]["session_count"]
    assert all(len(item["events"]) == item["events_count"] for item in payload["sessions"])
    assert payload["artifact_excerpts"]
    assert all(len(item["text"]) <= 500 for item in payload["artifact_excerpts"])

    # Genuine and fake details carry their own facts.
    genuine = api.client.get(f"/api/validations/{created['genuine']['validation_id']}").json()
    assert genuine["status"] == "verified"
    assert genuine["score_bp"] == 8500
    assert [finding["rule_id"] for finding in genuine["findings"]] == ["R8"]
    assert genuine["review_item"] is None
    fake = api.client.get(f"/api/validations/{created['scripted_fake']['validation_id']}").json()
    assert fake["status"] == "flagged"
    assert fake["score_bp"] == 0
    assert fake["score"]["rule_deduction_bp"] == 14500
    assert fake["score"]["total_deduction_bp"] == 10000
    assert [finding["rule_id"] for finding in fake["findings"]] == [
        "R1",
        "R2",
        "R4",
        "R6",
        "R7",
    ]
    assert fake["review_item"] is None

    _assert_error(api.client.get("/api/validations/v_missing"), 404, "validation_not_found")


def test_evidence_run_errors_do_not_create_validations(
    api: ApiHarness, tmp_path: Path, keys_dir: Path
) -> None:
    assert _ingest(api.client, "padded").status_code == 201
    sessions = _sessions(api.client, "u_demo_padded")
    consent = _consent(
        api.client, "u_demo_padded", [sessions[0]["session_id"]], ttl_days=1
    ).json()

    _assert_error(_run(api.client, "c_missing"), 404, "consent_not_found")

    # Force the consent into the past: the API only creates future expiries.
    with session_scope(api.factory) as db:
        db.execute(
            update(Consent)
            .where(Consent.id == consent["consent_id"])
            .values(expires_at="2020-01-01T00:00:00Z")
        )
    error = _assert_error(_run(api.client, consent["consent_id"]), 409, "consent_inactive")
    assert "expired" in error["message"]

    with session_scope(api.factory) as db:
        db.execute(
            update(Consent)
            .where(Consent.id == consent["consent_id"])
            .values(expires_at="2999-01-01T00:00:00Z", revoked=True)
        )
    error = _assert_error(_run(api.client, consent["consent_id"]), 409, "consent_inactive")
    assert "revoked" in error["message"]

    with session_scope(api.factory) as db:
        db.execute(
            update(Consent)
            .where(Consent.id == consent["consent_id"])
            .values(revoked=False)
        )
        db.execute(delete(Event).where(Event.session_id == sessions[0]["session_id"]))
    _assert_error(_run(api.client, consent["consent_id"]), 422, "no_events")

    _assert_error(api.client.post("/api/evidence/run", json={}), 422, "invalid_request")
    _assert_error(
        api.client.post("/api/evidence/run", json={"consent_id": ""}), 422, "invalid_request"
    )
    with session_scope(api.factory) as db:
        assert db.scalars(select(Validation)).all() == []
        assert db.scalars(select(ReviewItem)).all() == []


# --------------------------------------------------------------------------- review decisions


def test_review_decision_flow_approve_and_reject(api: ApiHarness) -> None:
    # Two padded cases so both decisions are exercised (plus an extra stored batch
    # that is never put in the queue, to prove queue membership needs a validation).
    assert _ingest(api.client, "padded", seed=7).status_code == 201
    assert _ingest(api.client, "padded", seed=8).status_code == 201
    first_batch = _ingest(api.client, "padded", seed=0).json()["batch_id"]
    second_batch = _ingest(api.client, "padded", seed=1).json()["batch_id"]
    sessions = _sessions(api.client, "u_demo_padded")
    first_sessions = [s["session_id"] for s in sessions if s["batch_id"] == first_batch]
    second_sessions = [s["session_id"] for s in sessions if s["batch_id"] == second_batch]
    first_consent = _consent(api.client, "u_demo_padded", first_sessions).json()
    second_consent = _consent(api.client, "u_demo_padded", second_sessions).json()
    first = _run(api.client, first_consent["consent_id"]).json()
    second = _run(api.client, second_consent["consent_id"]).json()
    first_item = first["review_item_id"]
    second_item = second["review_item_id"]
    assert first_item != second_item

    queue = api.client.get("/api/review/queue").json()
    assert queue["count"] == 2
    assert {item["item_id"] for item in queue["items"]} == {first_item, second_item}

    # Bad decisions/notes leave the item pending.
    _assert_error(
        api.client.post(
            f"/api/review/{first_item}/decision", json={"decision": "maybe", "note": "x"}
        ),
        422,
        "invalid_request",
    )
    _assert_error(
        api.client.post(f"/api/review/{first_item}/decision", json={"decision": "approve"}),
        422,
        "invalid_request",
    )
    for blank in ("", "   ", "\n"):
        _assert_error(
            api.client.post(
                f"/api/review/{first_item}/decision",
                json={"decision": "approve", "note": blank},
            ),
            422,
            "note_required",
        )
    assert api.client.get("/api/review/queue").json()["count"] == 2

    approved = api.client.post(
        f"/api/review/{first_item}/decision",
        json={"decision": "approve", "note": "  Submitted work, heavy spacing.  "},
    )
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert set(body) == {
        "item_id",
        "validation_id",
        "state",
        "decision",
        "reviewer",
        "note",
        "decided_at",
        "validation_status",
    }
    assert body["item_id"] == first_item
    assert body["validation_id"] == first["validation_id"]
    assert body["state"] == "approved"
    assert body["decision"] == "approve"
    assert body["reviewer"] == "demo-reviewer"
    assert body["note"] == "Submitted work, heavy spacing."
    assert body["decided_at"].endswith("Z")
    assert body["validation_status"] == "verified"

    # Queue views move with the decision while routed_status is preserved.
    assert [i["item_id"] for i in api.client.get("/api/review/queue").json()["items"]] == [
        second_item
    ]
    assert api.client.get("/api/review/queue?state=pending").json()["count"] == 1
    approved_items = api.client.get("/api/review/queue?state=approved").json()
    assert approved_items["state"] == "approved" and approved_items["count"] == 1
    approved_item = approved_items["items"][0]
    assert approved_item["item_id"] == first_item
    assert approved_item["state"] == "approved"
    assert approved_item["status"] == "verified"
    assert approved_item["routed_status"] == "needs_review"
    assert approved_item["decision"] == "approve"
    assert approved_item["note"] == "Submitted work, heavy spacing."
    assert approved_item["decided_at"] == body["decided_at"]
    assert approved_item["reviewer"] == "demo-reviewer"
    assert api.client.get("/api/review/queue?state=rejected").json()["count"] == 0
    assert api.client.get("/api/review/queue?state=all").json()["count"] == 2

    # Validation detail reflects the human decision.
    detail = api.client.get(f"/api/validations/{first['validation_id']}").json()
    assert detail["status"] == "verified"
    assert detail["routed_status"] == "needs_review"
    assert detail["reviewed"] is True
    assert detail["review"] == {
        "state": "approved",
        "decision": "approve",
        "reviewer": "demo-reviewer",
        "note": "Submitted work, heavy spacing.",
        "decided_at": body["decided_at"],
    }
    assert detail["review_item"]["state"] == "approved"
    assert detail["review_item"]["decision"] == "approve"
    assert detail["review_item"]["note"] == "Submitted work, heavy spacing."
    assert detail["review_item"]["decided_at"] == body["decided_at"]

    # A second decision is a conflict and changes nothing.
    _assert_error(
        api.client.post(
            f"/api/review/{first_item}/decision",
            json={"decision": "reject", "note": "Changed my mind"},
        ),
        409,
        "review_already_decided",
    )
    first_detail = api.client.get(f"/api/validations/{first['validation_id']}").json()
    assert first_detail["status"] == "verified"

    # Rejecting the other case flags it.
    rejected = api.client.post(
        f"/api/review/{second_item}/decision",
        json={"decision": "reject", "note": "Reused artifacts."},
    )
    assert rejected.status_code == 200
    assert rejected.json()["state"] == "rejected"
    assert rejected.json()["validation_status"] == "flagged"
    rejected_detail = api.client.get(f"/api/validations/{second['validation_id']}").json()
    assert rejected_detail["status"] == "flagged"
    assert rejected_detail["routed_status"] == "needs_review"
    assert rejected_detail["reviewed"] is True
    assert rejected_detail["review"]["decision"] == "reject"
    assert api.client.get("/api/review/queue?state=all").json()["count"] == 2
    assert api.client.get("/api/review/queue?state=pending").json()["count"] == 0

    # Unknown items and bad query values.
    _assert_error(
        api.client.post(
            "/api/review/ri_missing/decision", json={"decision": "approve", "note": "x"}
        ),
        404,
        "review_item_not_found",
    )
    _assert_error(api.client.get("/api/review/queue?state=bogus"), 422, "invalid_request")


# --------------------------------------------------------------------------- pages / errors / keys


def test_review_console_page_and_static_assets(api: ApiHarness) -> None:
    page = api.client.get("/review")
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    html = page.text
    assert "Sentinel" in html
    assert '/static/style.css' in html
    assert '/static/review.js' in html

    script = api.client.get("/static/review.js")
    assert script.status_code == 200
    assert "javascript" in script.headers["content-type"]
    assert "textContent" in script.text  # untrusted text is rendered as text, not HTML
    style = api.client.get("/static/style.css")
    assert style.status_code == 200
    assert style.headers["content-type"].startswith("text/css")

    root = api.client.get("/", follow_redirects=False)
    assert root.status_code == 307
    assert root.headers["location"] == "/review"


def test_error_envelope_for_unknown_routes_methods_and_bad_json(api: ApiHarness) -> None:
    _assert_error(api.client.get("/api/does-not-exist"), 404, "not_found")
    _assert_error(api.client.get("/api/consents"), 405, "method_not_allowed")
    _assert_error(
        api.client.post(
            "/api/consents",
            content="{not json",
            headers={"content-type": "application/json"},
        ),
        422,
        "invalid_request",
    )
    _assert_error(api.client.post("/api/consents", json={"user_id": 5}), 422, "invalid_request")


def test_missing_signer_key_returns_503_on_ingest_only(
    tmp_path: Path, session_factory: sessionmaker[Session]
) -> None:
    empty_keys = tmp_path / "empty_keys"
    empty_keys.mkdir()
    settings = _settings(tmp_path, empty_keys, name="nokeys")
    app = create_app(settings=settings, session_factory=session_factory)
    with TestClient(app) as client:
        assert app.state.signer is None
        error = _assert_error(_ingest(client, "genuine"), 503, "signer_unavailable")
        assert "sentinel.keys init" in error["message"]
        # Endpoints that do not need the signer still work.
        _assert_error(client.get("/api/users/u_demo_genuine/sessions"), 404, "unknown_user")
        assert client.get("/review").status_code == 200
    assert not any(empty_keys.iterdir())


def test_app_is_lazy_about_database_until_first_request(tmp_path: Path) -> None:
    db_path = tmp_path / "lazy" / "sentinel.db"
    keys_dir = tmp_path / "lazy_keys"
    settings = Settings(
        _env_file=None,
        sentinel_db=str(db_path),
        sentinel_keys_dir=str(keys_dir),
        rules_version=RULES_VERSION,
    )
    app = create_app(settings=settings)
    assert app.state.session_factory is None
    assert app.state.signer is None
    assert not db_path.exists()
    assert not keys_dir.exists()

    with TestClient(app) as client:
        _assert_error(client.get("/api/users/u_demo_genuine/sessions"), 404, "unknown_user")
        assert db_path.exists()  # opened and migrated on first use
        assert not keys_dir.exists()
        _assert_error(_ingest(client, "genuine"), 503, "signer_unavailable")
        assert not keys_dir.exists()
    factory = app.state.session_factory
    assert factory is not None
    factory.kw["bind"].dispose()
