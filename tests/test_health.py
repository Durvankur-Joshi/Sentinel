"""B6: startup configuration validation, demo banner and `GET /api/health`."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from sentinel.anchor import AnchorError
from sentinel.app import WEB_DIR, create_app
from sentinel.config import Settings
from sentinel.startup import (
    check_keys,
    check_llm,
    emit_startup_report,
    startup_banner_lines,
    validate_settings,
)

REGISTRY = "0x" + "ab" * 20
ADDRESS_KEY = "0x" + "cd" * 20


def _messages(settings: Settings) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for issue in validate_settings(settings, WEB_DIR):
        out.setdefault(issue.field, []).append(issue.message)
    return out


def test_validate_settings_reports_clear_messages_without_echoing_secrets() -> None:
    settings = Settings(
        _env_file=None,
        deployer_private_key=ADDRESS_KEY,
        registry_address="0x1234",
        sepolia_rpc_url="ftp://bad",
        explorer_url="not-a-url",
        chain_id=0,
        chain_name="",
        gemini_api_key="short-secret",
        sentinel_model="",
        sentinel_model_fallback="",
        rules_version="",
        agent_max_calls=0,
        agent_token_ceiling=0,
    )
    issues = validate_settings(settings, WEB_DIR)
    by_field = {issue.field: issue for issue in issues}
    assert by_field["DEPLOYER_PRIVATE_KEY"].level == "error"
    assert "looks like an address, not a key" in by_field["DEPLOYER_PRIVATE_KEY"].message
    assert "40-character hex address" in by_field["REGISTRY_ADDRESS"].message
    assert "http(s) URL" in by_field["SEPOLIA_RPC_URL"].message
    assert "http(s) URL" in by_field["EXPLORER_URL"].message
    assert "positive integer" in by_field["CHAIN_ID"].message
    assert "required" in by_field["SENTINEL_MODEL"].message
    assert "required" in by_field["SENTINEL_MODEL_FALLBACK"].message
    assert "too short" in by_field["GEMINI_API_KEY"].message
    assert all("short-secret" not in issue.message for issue in issues)
    assert all(ADDRESS_KEY not in issue.message for issue in issues)
    # Errors sort before warnings.
    levels = [issue.level for issue in issues]
    assert levels == sorted(levels, key=lambda level: 0 if level == "error" else 1)


def test_validate_settings_accepts_sepolia_configuration(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        registry_address=REGISTRY,
        sepolia_rpc_url="https://rpc.example.invalid",
        gemini_api_key="x" * 30,
        sentinel_model="gemini-test",
        sentinel_model_fallback="gemini-fallback",
        deployer_private_key="ab" * 32,
    )
    issues = validate_settings(settings, WEB_DIR)
    assert not [issue for issue in issues if issue.level == "error"]
    assert all(issue.field != "DEPLOYER_PRIVATE_KEY" for issue in issues)
    assert all(issue.field != "REGISTRY_ADDRESS" for issue in issues)
    assert not [issue for issue in issues if issue.field == "GEMINI_API_KEY"]


def test_validate_settings_rejects_short_and_non_hex_keys() -> None:
    short = Settings(_env_file=None, deployer_private_key="0x" + "ab" * 10)
    non_hex = Settings(_env_file=None, deployer_private_key="0x" + "zz" * 32)
    assert "64 hex characters" in _messages(short)["DEPLOYER_PRIVATE_KEY"][0]
    assert "only hex characters" in _messages(non_hex)["DEPLOYER_PRIVATE_KEY"][0]


def test_validate_settings_warns_when_registry_has_no_rpc() -> None:
    settings = Settings(_env_file=None, registry_address=REGISTRY, sepolia_rpc_url="")
    issues = _messages(settings)
    assert any("SEPOLIA_RPC_URL is empty" in text for text in issues["SEPOLIA_RPC_URL"])


def test_demo_banner_lists_llm_and_chain_features(
    tmp_path: Path, keys_dir: Path, capsys: Any
) -> None:
    settings = Settings(
        _env_file=None,
        sentinel_db=str(tmp_path / "banner.db"),
        sentinel_keys_dir=str(keys_dir),
        sentinel_demo_mode=True,
        gemini_api_key="",
        registry_address=REGISTRY,
        sepolia_rpc_url="https://rpc.example.invalid",
    )
    lines = startup_banner_lines(settings)
    text = "\n".join(lines)
    assert "demo mode enabled" in text
    assert "deterministic fallback" in text
    assert "Chain: configured (Sepolia" in text
    assert "Demo controls: enabled" in text

    app = create_app(settings=settings)
    with TestClient(app) as client:
        assert client.get("/app").status_code == 200
    captured = capsys.readouterr().out
    assert "=== Sentinel demo mode enabled ===" in captured
    assert "LLM Reviewer: deterministic fallback" in captured
    assert "Chain: configured (Sepolia" in captured

    live = settings.model_copy(update={"gemini_api_key": "x" * 30})
    live_banner = "\n".join(startup_banner_lines(live))
    assert "LLM Reviewer: live" in live_banner
    no_chain = settings.model_copy(update={"registry_address": "", "sepolia_rpc_url": ""})
    assert "Chain: not configured" in "\n".join(startup_banner_lines(no_chain))


def test_emit_startup_report_prints_validation_messages(
    tmp_path: Path, keys_dir: Path
) -> None:
    import io

    settings = Settings(
        _env_file=None,
        sentinel_db=str(tmp_path / "emit.db"),
        sentinel_keys_dir=str(keys_dir),
        deployer_private_key=ADDRESS_KEY,
    )
    stream = io.StringIO()
    issues = emit_startup_report(settings, WEB_DIR, stream=stream)
    output = stream.getvalue()
    assert "DEPLOYER_PRIVATE_KEY looks like an address, not a key" in output
    assert any(issue.field == "DEPLOYER_PRIVATE_KEY" for issue in issues)


def test_health_endpoint_reports_components_and_hides_secrets(
    tmp_path: Path, keys_dir: Path, session_factory: sessionmaker[Session]
) -> None:
    secret = "gemini-secret-value-1234567890"
    settings = Settings(
        _env_file=None,
        sentinel_db=str(tmp_path / "health.db"),
        sentinel_keys_dir=str(keys_dir),
        gemini_api_key=secret,
        sentinel_model="gemini-test",
        sentinel_model_fallback="gemini-fallback",
        registry_address="",
        sepolia_rpc_url="",
    )
    app = create_app(settings=settings, session_factory=session_factory)
    with TestClient(app) as client:
        response = client.get("/api/health")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "ok"
        assert body["db"] == {"status": "ok", "ok": True}
        assert body["keys"]["status"] == "ok"
        assert body["keys"]["issuer"] is True
        assert body["keys"]["signer"] is True
        assert body["keys"]["holder"] is True
        assert body["llm"]["status"] == "live"
        assert body["llm"]["mode"] == "live"
        assert body["chain"]["status"] == "not_configured"
        assert body["chain"]["configured"] is False
        assert body["demo_mode"] is False
        assert body["config"]["errors"] == []
        assert secret not in response.text
        assert "ab" * 20 not in response.text


def test_liveness_probe_returns_ok_without_touching_health_components(
    tmp_path: Path,
) -> None:
    settings = Settings(
        _env_file=None,
        sentinel_db=str(tmp_path / "liveness.db"),
        sentinel_keys_dir=str(tmp_path / "missing_keys"),
    )
    app = create_app(settings=settings)
    with TestClient(app) as client:
        response = client.get("/healthz")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}
    assert not (tmp_path / "missing_keys").exists()


def test_health_reports_fallback_llm_and_missing_keys_without_creating_them(
    tmp_path: Path, session_factory: sessionmaker[Session]
) -> None:
    empty_keys = tmp_path / "no_keys_here"
    settings = Settings(
        _env_file=None,
        sentinel_db=str(tmp_path / "health_missing.db"),
        sentinel_keys_dir=str(empty_keys),
        gemini_api_key="",
    )
    assert check_llm(settings)["status"] == "fallback"
    keys = check_keys(settings)
    assert keys["ok"] is False and keys["status"] == "missing"
    assert not empty_keys.exists()

    app = create_app(settings=settings, session_factory=session_factory)
    with TestClient(app) as client:
        body = client.get("/api/health").json()
        assert body["status"] == "degraded"
        assert body["keys"]["status"] == "missing"
        assert body["llm"]["status"] == "fallback"
        assert body["llm"]["reachable"] is False
    assert not empty_keys.exists()


class _FakeRpc:
    def __init__(self, chain_id: str = "0xaa36a7", error: str | None = None) -> None:
        self.chain_id = chain_id
        self.error = error

    def call(self, method: str, params: list[Any]) -> Any:
        assert method == "eth_chainId"
        if self.error:
            raise AnchorError("rpc_unavailable", self.error)
        return self.chain_id


def test_health_checks_chain_rpc_reachability(
    tmp_path: Path, keys_dir: Path, session_factory: sessionmaker[Session]
) -> None:
    settings = Settings(
        _env_file=None,
        sentinel_db=str(tmp_path / "health_chain.db"),
        sentinel_keys_dir=str(keys_dir),
        gemini_api_key="",
        registry_address=REGISTRY,
        sepolia_rpc_url="https://rpc.example.invalid",
    )
    app = create_app(settings=settings, session_factory=session_factory)
    app.state.rpc_client = _FakeRpc()
    with TestClient(app) as client:
        body = client.get("/api/health").json()
        assert body["status"] == "ok"
        assert body["chain"]["status"] == "ok"
        assert body["chain"]["configured"] is True
        assert body["chain"]["rpc_reachable"] is True
        assert body["chain"]["chain_id"] == 11155111
        assert "rpc.example.invalid" not in client.get("/api/health").text

    app2 = create_app(settings=settings, session_factory=session_factory)
    app2.state.rpc_client = _FakeRpc(error="connection refused")
    with TestClient(app2) as client:
        body = client.get("/api/health").json()
        assert body["status"] == "degraded"
        assert body["chain"]["status"] == "unreachable"
        assert body["chain"]["rpc_reachable"] is False

    app3 = create_app(settings=settings, session_factory=session_factory)
    app3.state.rpc_client = _FakeRpc(chain_id="0x1")
    with TestClient(app3) as client:
        body = client.get("/api/health").json()
        assert body["chain"]["status"] == "wrong_network"
        assert body["status"] == "degraded"
