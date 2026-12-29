"""Startup configuration validation, demo banner and `GET /api/health` helpers.

The prototype must fail loudly on obvious `.env` mistakes without ever printing
a secret value. Validation therefore only reports field names, lengths and
format problems ("DEPLOYER_PRIVATE_KEY looks like an address, not a key") and
never echoes a key, API token or RPC credential.

[ASSUMPTION] "LLM reachable or fallback" in `/api/health` is checked from
configuration (API key plus model ids) rather than by making a paid network
call on every health request. Actual LLM calls still fall back deterministically
per request when the provider fails.
"""

from __future__ import annotations

import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, TextIO

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from sentinel.anchor import AnchorError, JsonRpcClient, chain_config
from sentinel.config import Settings
from sentinel.keys import load_private_key

ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
HEX_KEY_RE = re.compile(r"^(0x)?[0-9a-fA-F]{64}$")
_HEX_CHARS_RE = re.compile(r"^[0-9a-fA-F]+$")
_URL_RE = re.compile(r"^https?://\S+$")
SEPOLIA_CHAIN_ID = 11155111
MIN_GEMINI_KEY_LENGTH = 20


@dataclass(frozen=True)
class ConfigIssue:
    """One `.env` problem; `field` is the variable name, never its value."""

    level: str  # "error" or "warning"
    field: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


def _issue(level: str, field: str, message: str) -> ConfigIssue:
    return ConfigIssue(level=level, field=field, message=message)


def validate_settings(settings: Settings, web_dir: Path | None = None) -> list[ConfigIssue]:
    """Return every configuration problem found, most severe first.

    Only format/presence checks are made; nothing touches the network and no
    secret value is included in a message.
    """
    issues: list[ConfigIssue] = []

    # --- chain wiring -----------------------------------------------------
    if settings.chain_id <= 0:
        issues.append(_issue("error", "CHAIN_ID", "CHAIN_ID must be a positive integer"))
    elif settings.chain_id != SEPOLIA_CHAIN_ID:
        issues.append(
            _issue(
                "warning",
                "CHAIN_ID",
                f"CHAIN_ID is {settings.chain_id}; SentinelRegistry targets Sepolia "
                f"({SEPOLIA_CHAIN_ID})",
            )
        )
    if not settings.chain_name.strip():
        issues.append(_issue("warning", "CHAIN_NAME", "CHAIN_NAME is empty"))

    registry = settings.registry_address.strip()
    if registry:
        if not ADDRESS_RE.match(registry):
            issues.append(
                _issue(
                    "error",
                    "REGISTRY_ADDRESS",
                    "REGISTRY_ADDRESS must be a 0x-prefixed 40-character hex address",
                )
            )
        elif registry.lower() == "0x" + "0" * 40:
            issues.append(
                _issue("warning", "REGISTRY_ADDRESS", "REGISTRY_ADDRESS is the zero address")
            )
    else:
        issues.append(
            _issue(
                "warning",
                "REGISTRY_ADDRESS",
                "REGISTRY_ADDRESS is empty: anchoring and on-chain verification are disabled",
            )
        )

    rpc = settings.sepolia_rpc_url.strip()
    if rpc:
        if not _URL_RE.match(rpc):
            issues.append(
                _issue("error", "SEPOLIA_RPC_URL", "SEPOLIA_RPC_URL must be an http(s) URL")
            )
    elif registry and ADDRESS_RE.match(registry):
        issues.append(
            _issue(
                "warning",
                "SEPOLIA_RPC_URL",
                "SEPOLIA_RPC_URL is empty while REGISTRY_ADDRESS is set: the chain cannot be read",
            )
        )

    explorer = settings.explorer_url.strip()
    if explorer and not _URL_RE.match(explorer):
        issues.append(_issue("error", "EXPLORER_URL", "EXPLORER_URL must be an http(s) URL"))

    # --- deployer key -----------------------------------------------------
    deployer_key = settings.deployer_private_key.strip()
    if deployer_key:
        if ADDRESS_RE.match(deployer_key) or (
            not deployer_key.lower().startswith("0x")
            and len(deployer_key) == 40
            and _HEX_CHARS_RE.match(deployer_key)
        ):
            issues.append(
                _issue(
                    "error",
                    "DEPLOYER_PRIVATE_KEY",
                    "DEPLOYER_PRIVATE_KEY looks like an address, not a key",
                )
            )
        else:
            bare = deployer_key[2:] if deployer_key.lower().startswith("0x") else deployer_key
            if len(bare) != 64:
                issues.append(
                    _issue(
                        "error",
                        "DEPLOYER_PRIVATE_KEY",
                        "DEPLOYER_PRIVATE_KEY must be 64 hex characters "
                        f"(got {len(bare)} hex characters)",
                    )
                )
            elif not _HEX_CHARS_RE.match(bare):
                issues.append(
                    _issue(
                        "error",
                        "DEPLOYER_PRIVATE_KEY",
                        "DEPLOYER_PRIVATE_KEY must contain only hex characters (0-9, a-f)",
                    )
                )

    # --- LLM --------------------------------------------------------------
    gemini_key = settings.gemini_api_key.strip()
    if not gemini_key:
        issues.append(
            _issue(
                "warning",
                "GEMINI_API_KEY",
                "GEMINI_API_KEY is empty: LLM Reviewer and summary generation use "
                "deterministic fallback",
            )
        )
    elif len(gemini_key) < MIN_GEMINI_KEY_LENGTH:
        issues.append(
            _issue(
                "warning",
                "GEMINI_API_KEY",
                f"GEMINI_API_KEY looks too short ({len(gemini_key)} characters); "
                "live calls may fail and fall back",
            )
        )
    if not settings.sentinel_model.strip():
        issues.append(_issue("error", "SENTINEL_MODEL", "SENTINEL_MODEL is required"))
    if not settings.sentinel_model_fallback.strip():
        issues.append(
            _issue("error", "SENTINEL_MODEL_FALLBACK", "SENTINEL_MODEL_FALLBACK is required")
        )

    # --- remaining settings ----------------------------------------------
    if not settings.rules_version.strip():
        issues.append(_issue("error", "RULES_VERSION", "RULES_VERSION is required"))
    if settings.agent_max_calls <= 0:
        issues.append(_issue("error", "AGENT_MAX_CALLS", "AGENT_MAX_CALLS must be positive"))
    if settings.agent_token_ceiling <= 0:
        issues.append(
            _issue("error", "AGENT_TOKEN_CEILING", "AGENT_TOKEN_CEILING must be positive")
        )
    if not settings.sentinel_db.strip():
        issues.append(_issue("error", "SENTINEL_DB", "SENTINEL_DB is required"))
    if not settings.sentinel_keys_dir.strip():
        issues.append(_issue("error", "SENTINEL_KEYS_DIR", "SENTINEL_KEYS_DIR is required"))

    if web_dir is not None:
        try:
            chain_config(settings, web_dir)
        except AnchorError as exc:
            issues.append(_issue("error", "web/config.json", f"Chain configuration: {exc}"))

    # Errors first, stable order otherwise.
    issues.sort(key=lambda item: 0 if item.level == "error" else 1)
    return issues


def llm_mode(settings: Settings) -> str:
    """`live` when a key and both model ids are present, otherwise `fallback`."""
    configured = bool(
        settings.gemini_api_key.strip()
        and settings.sentinel_model.strip()
        and settings.sentinel_model_fallback.strip()
    )
    return "live" if configured else "fallback"


def chain_configured(settings: Settings) -> bool:
    """True when both a registry address and an RPC URL are present."""
    return bool(settings.registry_address.strip() and settings.sepolia_rpc_url.strip())


def startup_banner_lines(settings: Settings) -> list[str]:
    """Plain-text demo banner listing the features that are actually enabled."""
    llm = llm_mode(settings)
    if llm == "live":
        llm_line = (
            f"LLM Reviewer: live (model {settings.sentinel_model}, "
            f"fallback {settings.sentinel_model_fallback})"
        )
    else:
        llm_line = "LLM Reviewer: deterministic fallback (no API key or model ids)"
    if chain_configured(settings):
        registry = settings.registry_address.strip()
        chain_line = (
            f"Chain: configured ({settings.chain_name}, chain id {settings.chain_id}, "
            f"registry {registry})"
        )
    else:
        chain_line = "Chain: not configured (anchoring and on-chain checks disabled)"
    return [
        "=== Sentinel demo mode enabled ===",
        f"  {llm_line}",
        f"  {chain_line}",
        "  Demo controls: enabled (/api/demo/seed, Load demo scenarios buttons)",
        "  Pages: /app worker · /review reviewer · /issue operator · /v/{id} verifier",
        "  Data: synthetic profiles and testnet only; never real personal data",
    ]


def emit_startup_report(
    settings: Settings,
    web_dir: Path,
    *,
    stream: TextIO | None = None,
) -> list[ConfigIssue]:
    """Print config problems and (in demo mode) the banner; return the issues."""
    out = stream if stream is not None else sys.stdout
    issues = validate_settings(settings, web_dir)
    for issue in issues:
        label = "ERROR" if issue.level == "error" else "WARN"
        print(f"[sentinel config] {label} {issue.field}: {issue.message}", file=out)
    if settings.sentinel_demo_mode:
        for line in startup_banner_lines(settings):
            print(line, file=out)
    return issues


# --------------------------------------------------------------------------- health


def check_database(
    session_factory: sessionmaker[Session] | None,
) -> dict[str, Any]:
    """Open the configured DB lazily and run `SELECT 1`."""
    if session_factory is None:
        return {"status": "error", "ok": False, "detail": "database session factory not ready"}
    try:
        with session_factory() as session:
            session.execute(text("SELECT 1"))
        return {"status": "ok", "ok": True}
    except Exception as exc:  # pragma: no cover - depends on broken storage
        return {"status": "error", "ok": False, "detail": str(exc)}


def check_keys(settings: Settings) -> dict[str, Any]:
    """Check the three key files without creating keys or logging their contents."""
    files = {
        "issuer": settings.issuer_key_path,
        "signer": settings.rings_sim_key_path,
        "holder": settings.holder_key_path,
    }
    present: dict[str, bool] = {}
    detail: list[str] = []
    for label, path in files.items():
        ok = False
        if path.exists():
            try:
                load_private_key(path)
                ok = True
            except Exception:
                detail.append(f"{path.name} is unreadable")
        else:
            detail.append(f"{path.name} is missing")
        present[label] = ok
    all_ok = all(present.values())
    return {
        "status": "ok" if all_ok else "missing",
        "ok": all_ok,
        **present,
        "detail": "; ".join(detail) if detail else "issuer, signer and holder keys loaded",
    }


def check_llm(settings: Settings) -> dict[str, Any]:
    """Report whether live LLM calls are configured or deterministic fallback is used."""
    mode = llm_mode(settings)
    return {
        "status": mode,
        "mode": mode,
        "reachable": mode == "live",
        "model": settings.sentinel_model,
        "fallback_model": settings.sentinel_model_fallback,
        "detail": (
            "API key and model ids configured; live calls enabled, per-call failure falls back"
            if mode == "live"
            else "No API key or model ids; deterministic fallback is always used"
        ),
    }


def check_chain(
    settings: Settings,
    web_dir: Path,
    rpc: JsonRpcClient | None = None,
) -> dict[str, Any]:
    """Check RPC reachability and chain id without exposing credentials."""
    try:
        chain = chain_config(settings, web_dir)
    except AnchorError as exc:
        return {
            "status": "error",
            "configured": False,
            "rpc_reachable": False,
            "detail": str(exc),
        }
    registry = chain["registry"]
    rpc_url = chain["rpcUrl"]
    configured = bool(registry and rpc_url)
    result: dict[str, Any] = {
        "configured": configured,
        "chain_id": chain["chainId"],
        "registry_configured": bool(registry),
        "rpc_configured": bool(rpc_url),
    }
    if not configured:
        result.update(
            status="not_configured",
            rpc_reachable=False,
            detail=(
                "Set REGISTRY_ADDRESS and SEPOLIA_RPC_URL to enable anchoring "
                "and on-chain checks"
            ),
        )
        return result
    client = rpc if rpc is not None else JsonRpcClient(rpc_url, timeout=5.0)
    try:
        rpc_chain_id = int(str(client.call("eth_chainId", [])), 16)
    except AnchorError as exc:
        result.update(status="unreachable", rpc_reachable=False, detail=str(exc))
        return result
    except (TypeError, ValueError) as exc:
        result.update(
            status="unreachable", rpc_reachable=False, detail=f"invalid chain id from RPC: {exc}"
        )
        return result
    if rpc_chain_id != int(chain["chainId"]):
        result.update(
            status="wrong_network",
            rpc_reachable=True,
            rpc_chain_id=rpc_chain_id,
            detail=(
                f"RPC is on chain {rpc_chain_id}, expected {chain['chainId']}"
            ),
        )
        return result
    result.update(
        status="ok",
        rpc_reachable=True,
        rpc_chain_id=rpc_chain_id,
        detail=f"RPC reachable on chain {rpc_chain_id}",
    )
    return result


__all__ = [
    "MIN_GEMINI_KEY_LENGTH",
    "SEPOLIA_CHAIN_ID",
    "ConfigIssue",
    "chain_configured",
    "check_chain",
    "check_database",
    "check_keys",
    "check_llm",
    "emit_startup_report",
    "llm_mode",
    "startup_banner_lines",
    "validate_settings",
]
