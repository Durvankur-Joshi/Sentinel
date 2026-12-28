"""API tests for the D4 surface: chain config, anchor receipt checks, /issue page."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from sentinel.anchor import ANCHORED_TOPIC
from sentinel.app import create_app
from sentinel.config import Settings
from sentinel.db import session_scope
from sentinel.models import AuditLog

RULES_VERSION = "2026.12-a-test"
REGISTRY = "0x" + "ab" * 20
TX_HASH = "0x" + "1a" * 32
ISSUER_ADDRESS = "0x" + "cd" * 20
BLOCK = 16
EVENT_TIMESTAMP = 1766817600


class FakeRpc:
    """Mutable JSON-RPC fake; set `.receipt` before calling the anchor endpoint."""

    def __init__(self, *, chain_id: str = "0xaa36a7") -> None:
        self.chain_id = chain_id
        self.receipt: Any = None
        self.calls: list[tuple[str, list[Any]]] = []

    def call(self, method: str, params: list[Any]) -> Any:
        self.calls.append((method, params))
        if method == "eth_chainId":
            return self.chain_id
        if method == "eth_getTransactionReceipt":
            return self.receipt
        raise AssertionError(f"unexpected RPC method {method}")


def _receipt(record_hash: str, *, logs: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    if logs is None:
        logs = [
            {
                "address": REGISTRY,
                "topics": [
                    ANCHORED_TOPIC,
                    "0x" + record_hash.lower(),
                    "0x" + "0" * 24 + ISSUER_ADDRESS[2:],
                ],
                "data": "0x" + EVENT_TIMESTAMP.to_bytes(32, "big").hex(),
            }
        ]
    return {
        "status": "0x1",
        "blockNumber": hex(BLOCK),
        "to": REGISTRY,
        "logs": logs,
    }


class ApiHarness(NamedTuple):
    client: TestClient
    settings: Settings
    factory: sessionmaker[Session]
    app: FastAPI
    rpc: FakeRpc


def _settings(tmp_path: Path, keys_dir: Path, *, configure_chain: bool = True) -> Settings:
    kwargs: dict[str, Any] = {
        "_env_file": None,
        "sentinel_db": str(tmp_path / "api_d4.db"),
        "sentinel_keys_dir": str(keys_dir),
        "rules_version": RULES_VERSION,
    }
    if configure_chain:
        kwargs.update(
            sepolia_rpc_url="https://rpc.example.invalid",
            registry_address=REGISTRY,
            chain_id=11155111,
            explorer_url="https://sepolia.etherscan.io",
        )
    return Settings(**kwargs)


@pytest.fixture
def api(
    tmp_path: Path, keys_dir: Path, session_factory: sessionmaker[Session]
) -> Iterator[ApiHarness]:
    settings = _settings(tmp_path, keys_dir)
    app = create_app(settings=settings, session_factory=session_factory)
    rpc = FakeRpc()
    app.state.rpc_client = rpc
    with TestClient(app) as client:
        yield ApiHarness(
            client=client, settings=settings, factory=session_factory, app=app, rpc=rpc
        )


def _assert_error(response: Any, status: int, code: str) -> dict[str, str]:
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message"}
    assert body["error"]["code"] == code
    assert isinstance(body["error"]["message"], str) and body["error"]["message"]
    return body["error"]


def _issue_record(client: TestClient, persona: str = "genuine", seed: int = 7) -> dict[str, Any]:
    ingested = client.post(f"/api/demo/ingest/{persona}", json={"seed": seed})
    assert ingested.status_code == 201, ingested.text
    user_id = ingested.json()["user_id"]
    sessions = client.get(f"/api/users/{user_id}/sessions").json()["sessions"]
    consent = client.post(
        "/api/consents",
        json={
            "user_id": user_id,
            "session_ids": [item["session_id"] for item in sessions],
            "purpose": "D4 API test",
            "ttl_days": 7,
        },
    )
    assert consent.status_code == 201, consent.text
    validation = client.post(
        "/api/evidence/run", json={"consent_id": consent.json()["consent_id"]}
    )
    assert validation.status_code == 201, validation.text
    assert validation.json()["status"] == "verified"
    record = client.post("/api/records", json={"validation_id": validation.json()["validation_id"]})
    assert record.status_code == 201, record.text
    return record.json()


def test_chain_config_endpoint_reflects_environment(api: ApiHarness) -> None:
    response = api.client.get("/api/config/chain")
    assert response.status_code == 200
    assert response.json() == {
        "chainId": 11155111,
        "rpcUrl": "https://rpc.example.invalid",
        "registry": REGISTRY,
        "explorer": "https://sepolia.etherscan.io",
    }


def test_anchor_endpoint_verifies_receipt_before_storing(api: ApiHarness) -> None:
    record = _issue_record(api.client)
    record_id = record["record_id"]
    record_hash = record["record_hash"]
    url = f"/api/records/{record_id}/anchor"

    # A random / malformed tx hash is rejected before any RPC call.
    error = _assert_error(
        api.client.post(url, json={"tx_hash": "0x1234", "block": BLOCK, "chain_id": 11155111}),
        400,
        "invalid_tx_hash",
    )
    assert "32-byte" in error["message"]
    assert api.rpc.calls == []

    # Wrong chain id in the body is rejected before RPC.
    _assert_error(
        api.client.post(
            url, json={"tx_hash": TX_HASH, "block": BLOCK, "chain_id": 1}
        ),
        400,
        "chain_mismatch",
    )
    assert api.rpc.calls == []

    # Pending / missing receipt.
    api.rpc.receipt = None
    _assert_error(
        api.client.post(url, json={"tx_hash": TX_HASH, "block": BLOCK, "chain_id": 11155111}),
        409,
        "receipt_not_found",
    )

    # Receipt exists but has no Anchored event for this hash.
    api.rpc.receipt = _receipt(record_hash, logs=[])
    error = _assert_error(
        api.client.post(url, json={"tx_hash": TX_HASH, "block": BLOCK, "chain_id": 11155111}),
        400,
        "anchor_event_not_found",
    )
    assert record_hash in error["message"]

    # Receipt has an Anchored event, for a different hash.
    api.rpc.receipt = _receipt("f" * 64)
    _assert_error(
        api.client.post(url, json={"tx_hash": TX_HASH, "block": BLOCK, "chain_id": 11155111}),
        400,
        "anchor_event_not_found",
    )

    # Failed tx.
    failed = _receipt(record_hash)
    failed["status"] = "0x0"
    api.rpc.receipt = failed
    _assert_error(
        api.client.post(url, json={"tx_hash": TX_HASH, "block": BLOCK, "chain_id": 11155111}),
        400,
        "tx_failed",
    )

    # None of the rejected attempts changed the record.
    fetched = api.client.get(f"/api/records/{record_id}")
    assert fetched.status_code == 200
    assert fetched.json()["anchor"] == {
        "tx": None,
        "chain_id": None,
        "block": None,
        "anchored_at": None,
    }

    # Valid receipt: accepted and stored with anchor metadata.
    api.rpc.receipt = _receipt(record_hash)
    anchored = api.client.post(
        url, json={"tx_hash": "0x" + "1A" * 32, "block": BLOCK, "chain_id": 11155111}
    )
    assert anchored.status_code == 200, anchored.text
    body = anchored.json()
    assert body["anchor"]["tx"] == TX_HASH
    assert body["anchor"]["chain_id"] == 11155111
    assert body["anchor"]["block"] == BLOCK
    assert body["anchor"]["anchored_at"] is not None
    assert body["record_hash"] == record_hash
    assert "salts" not in anchored.text
    assert api.rpc.calls == [
        ("eth_chainId", []),
        ("eth_getTransactionReceipt", [TX_HASH]),
    ] * 5

    # Second anchor is refused; no silent overwrite.
    _assert_error(
        api.client.post(url, json={"tx_hash": TX_HASH, "block": BLOCK, "chain_id": 11155111}),
        409,
        "already_anchored",
    )

    with session_scope(api.factory) as db:
        audited = db.scalars(
            select(AuditLog).where(
                AuditLog.action == "record.anchored", AuditLog.ref == record_id
            )
        ).all()
        assert len(audited) == 1
        assert audited[0].detail["tx_hash"] == TX_HASH
        assert audited[0].detail["issuer_address"] == ISSUER_ADDRESS


def test_anchor_request_validation_and_missing_config(
    tmp_path: Path, keys_dir: Path, session_factory: sessionmaker[Session]
) -> None:
    settings = _settings(tmp_path, keys_dir, configure_chain=False)
    app = create_app(settings=settings, session_factory=session_factory)
    with TestClient(app) as client:
        # No env chain values: falls back to web/config.json (empty rpc/registry).
        config = client.get("/api/config/chain")
        assert config.status_code == 200
        assert config.json()["chainId"] == 11155111
        assert config.json()["registry"] == ""
        assert config.json()["rpcUrl"] == ""

        record = _issue_record(client, seed=8)
        url = f"/api/records/{record['record_id']}/anchor"
        _assert_error(
            client.post(url, json={"tx_hash": TX_HASH, "block": BLOCK, "chain_id": 11155111}),
            503,
            "registry_not_configured",
        )
        _assert_error(
            client.post(url, json={"tx_hash": ""}),
            422,
            "invalid_request",
        )
        _assert_error(
            client.post(url, json={"tx_hash": TX_HASH, "block": True, "chain_id": 11155111}),
            422,
            "invalid_request",
        )
        _assert_error(
            client.post(url, json={"tx_hash": TX_HASH, "block": BLOCK, "chain_id": 11155111}),
            503,
            "registry_not_configured",
        )
        _assert_error(client.post("/api/records/r_missing/anchor", json={
            "tx_hash": TX_HASH, "block": BLOCK, "chain_id": 11155111
        }), 404, "record_not_found")


def test_rpc_not_configured_when_registry_is_set(
    tmp_path: Path, keys_dir: Path, session_factory: sessionmaker[Session]
) -> None:
    settings = Settings(
        _env_file=None,
        sentinel_db=str(tmp_path / "api_d4_rpc.db"),
        sentinel_keys_dir=str(keys_dir),
        rules_version=RULES_VERSION,
        registry_address=REGISTRY,
    )
    app = create_app(settings=settings, session_factory=session_factory)
    with TestClient(app) as client:
        record = _issue_record(client, seed=9)
        _assert_error(
            client.post(
                f"/api/records/{record['record_id']}/anchor",
                json={"tx_hash": TX_HASH, "block": BLOCK, "chain_id": 11155111},
            ),
            503,
            "rpc_not_configured",
        )


def test_revoke_with_tx_and_anchor_after_revoke(api: ApiHarness) -> None:
    record = _issue_record(api.client)
    record_id = record["record_id"]
    revoke = api.client.post(
        f"/api/records/{record_id}/revoke",
        json={"reason": "issued to the wrong worker", "revoke_tx": TX_HASH},
    )
    assert revoke.status_code == 200, revoke.text
    assert revoke.json()["revoke_tx"] == TX_HASH
    revocations = api.client.get("/api/revocations").json()
    assert any(row["record_id"] == record_id for row in revocations["revocations"])

    _assert_error(
        api.client.post(
            f"/api/records/{record_id}/anchor",
            json={"tx_hash": TX_HASH, "block": BLOCK, "chain_id": 11155111},
        ),
        409,
        "record_revoked",
    )


def test_issue_and_verify_pages_load_pinned_ethers_and_chain_assets(api: ApiHarness) -> None:
    issue_page = api.client.get("/issue")
    assert issue_page.status_code == 200
    assert "/static/issue.js" in issue_page.text
    assert "/static/chain.js" in issue_page.text
    assert "/static/style.css" in issue_page.text
    assert "ethers@6.15.0" in issue_page.text

    verify_page = api.client.get("/v/p_whatever")
    assert verify_page.status_code == 200
    assert "ethers@6.15.0" in verify_page.text
    assert "/static/chain.js" in verify_page.text
    assert "/static/verify.js" in verify_page.text

    for asset in ("issue.js", "chain.js", "config.json", "issue.html", "verify.html"):
        response = api.client.get(f"/static/{asset}")
        assert response.status_code == 200, asset

    # Config asset contains no secrets, only public chain settings.
    config = api.client.get("/static/config.json").json()
    assert set(config) == {"chainId", "rpcUrl", "registry", "explorer"}
