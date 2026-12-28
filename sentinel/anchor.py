"""On-chain anchor verification and chain configuration (spec sections 9.2-9.7, 10).

`POST /api/records/{id}/anchor` never trusts the client's claim that a
transaction anchored a record. The server reads the transaction receipt from
the configured Sepolia RPC, checks that the transaction succeeded, called the
configured registry, and emitted an `Anchored` event for this exact 32-byte
record hash, then stores the verified anchor details.

Only the record hash goes on-chain; this module never sends names, salts,
disclosures or logs anywhere. The chain configuration comes from
`sentinel/web/config.json` with non-empty environment values overriding it,
so a successor testnet is a config change only (spec 9.6).
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from eth_utils import keccak
from sqlalchemy.orm import Session

from sentinel.config import Settings
from sentinel.db import utc_now_iso, write_audit
from sentinel.features import format_ts
from sentinel.models import Record, Revocation

# keccak256("Anchored(bytes32,address,uint64)") - topic0 of the contract event.
ANCHORED_TOPIC = "0x" + keccak(text="Anchored(bytes32,address,uint64)").hex()
TX_HASH_RE = re.compile(r"^0x[0-9a-fA-F]{64}$")
ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")

DEFAULT_CHAIN_CONFIG: dict[str, Any] = {
    "chainId": 11155111,
    "rpcUrl": "",
    "registry": "",
    "explorer": "https://sepolia.etherscan.io",
}
CHAIN_CONFIG_KEYS = ("chainId", "rpcUrl", "registry", "explorer")


class AnchorError(ValueError):
    """Anchor operation refused or could not be verified; `code` is the API code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _normalize_config(raw: Any) -> dict[str, Any]:
    base = dict(DEFAULT_CHAIN_CONFIG)
    if isinstance(raw, dict):
        for key in CHAIN_CONFIG_KEYS:
            if key in raw and raw[key] is not None:
                base[key] = raw[key]
    try:
        base["chainId"] = int(base["chainId"])
    except (TypeError, ValueError) as exc:
        raise AnchorError("invalid_chain_config", "chainId must be an integer") from exc
    for key in ("rpcUrl", "registry", "explorer"):
        if not isinstance(base[key], str):
            raise AnchorError("invalid_chain_config", f"{key} must be a string")
        base[key] = base[key].strip()
    base["explorer"] = base["explorer"].rstrip("/")
    return {key: base[key] for key in CHAIN_CONFIG_KEYS}


def chain_config(settings: Settings, web_dir: Path) -> dict[str, Any]:
    """Read `web/config.json`, then apply explicitly set non-empty env values.

    `Settings.model_fields_set` tells us which fields came from the environment
    (or `.env`) rather than defaults, so editing either file works and empty
    `.env.example` placeholders do not erase a configured registry.
    """
    config_path = web_dir / "config.json"
    raw: Any = {}
    if config_path.exists():
        try:
            raw = json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise AnchorError("invalid_chain_config", f"could not read {config_path}") from exc
    config = _normalize_config(raw)

    fields_set = settings.model_fields_set
    if "chain_id" in fields_set and settings.chain_id:
        config["chainId"] = int(settings.chain_id)
    if "explorer_url" in fields_set and settings.explorer_url.strip():
        config["explorer"] = settings.explorer_url.strip().rstrip("/")
    if "sepolia_rpc_url" in fields_set and settings.sepolia_rpc_url.strip():
        config["rpcUrl"] = settings.sepolia_rpc_url.strip()
    if "registry_address" in fields_set and settings.registry_address.strip():
        config["registry"] = settings.registry_address.strip()
    return {
        "chainId": int(config["chainId"]),
        "rpcUrl": str(config["rpcUrl"]),
        "registry": str(config["registry"]),
        "explorer": str(config["explorer"]),
    }


Transport = Callable[[str, bytes, float], bytes]


class JsonRpcClient:
    """Minimal JSON-RPC 2.0 client (only the few read calls anchoring needs).

    `transport(url, data, timeout) -> bytes` is injectable so tests never touch
    the network. Errors become AnchorError with stable API codes.
    """

    def __init__(self, url: str, *, timeout: float = 15.0, transport: Transport | None = None):
        self.url = url
        self.timeout = timeout
        self.transport = transport

    def call(self, method: str, params: list[Any]) -> Any:
        if not self.url:
            raise AnchorError(
                "rpc_not_configured",
                "SEPOLIA_RPC_URL (or web/config.json rpcUrl) is not configured",
            )
        payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        data = json.dumps(payload).encode("utf-8")
        transport = self.transport or _default_transport
        try:
            raw = transport(self.url, data, self.timeout)
        except AnchorError:
            raise
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise AnchorError("rpc_unavailable", f"could not reach the RPC: {exc}") from exc
        try:
            response = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
        except (UnicodeDecodeError, ValueError) as exc:
            raise AnchorError("rpc_error", "RPC returned a non-JSON response") from exc
        if not isinstance(response, dict):
            raise AnchorError("rpc_error", "RPC returned an unexpected response")
        if response.get("error") is not None:
            error = response["error"]
            message = error.get("message", str(error)) if isinstance(error, dict) else str(error)
            raise AnchorError("rpc_error", f"RPC error: {message}")
        if "result" not in response:
            raise AnchorError("rpc_error", "RPC response had no result")
        return response["result"]


def _default_transport(url: str, data: bytes, timeout: float) -> bytes:
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        return response.read()


def _parse_quantity(value: Any, what: str) -> int:
    """Parse a JSON-RPC hex quantity (or int for tolerant fakes)."""
    if isinstance(value, bool):
        raise AnchorError("rpc_error", f"RPC returned an invalid {what}")
    if isinstance(value, int) and value >= 0:
        return value
    if isinstance(value, str) and value.startswith(("0x", "0X")):
        try:
            parsed = int(value, 16)
        except ValueError as exc:
            raise AnchorError("rpc_error", f"RPC returned an invalid {what}") from exc
        if parsed < 0:
            raise AnchorError("rpc_error", f"RPC returned an invalid {what}")
        return parsed
    raise AnchorError("rpc_error", f"RPC returned an invalid {what}")


def _clock(now: datetime | None) -> datetime:
    current = now if now is not None else datetime.now(UTC)
    if current.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    return current


def _find_anchor_event(
    receipt: dict[str, Any], *, registry: str, record_hash: str
) -> tuple[str, int]:
    """Return (issuer address from event topic, timestamp) for the exact hash."""
    logs = receipt.get("logs")
    if not isinstance(logs, list):
        logs = []
    want_topic = "0x" + record_hash.lower().removeprefix("0x")
    expected_hash_topic = "0x" + record_hash.lower().removeprefix("0x").rjust(64, "0")
    for log in logs:
        if not isinstance(log, dict):
            continue
        address = log.get("address")
        if not isinstance(address, str) or address.lower() != registry.lower():
            continue
        topics = log.get("topics")
        if not isinstance(topics, list) or len(topics) < 3:
            continue
        if not all(isinstance(topic, str) for topic in topics):
            continue
        if topics[0].lower() != ANCHORED_TOPIC:
            continue
        if topics[1].lower() != expected_hash_topic:
            continue
        raw_issuer = topics[2].lower()
        if not raw_issuer.startswith("0x") or len(raw_issuer) != 66:
            continue
        issuer = "0x" + raw_issuer[-40:]
        data = log.get("data")
        if not isinstance(data, str) or not data.startswith(("0x", "0X")) or len(data) < 3:
            raise AnchorError("anchor_event_not_found", "Anchored event has no readable timestamp")
        try:
            timestamp = int(data, 16)
        except ValueError as exc:
            raise AnchorError(
                "anchor_event_not_found", "Anchored event timestamp is invalid"
            ) from exc
        if timestamp <= 0:
            raise AnchorError("anchor_event_not_found", "Anchored event timestamp is invalid")
        return issuer, timestamp
    raise AnchorError(
        "anchor_event_not_found",
        f"transaction has no Anchored event for record hash {want_topic}",
    )


def anchor_record(
    db: Session,
    record_id: str,
    *,
    tx_hash: str,
    block: int,
    chain_id: int,
    chain: dict[str, Any],
    rpc: JsonRpcClient | None = None,
    now: datetime | None = None,
) -> Record:
    """Verify an anchor transaction receipt and store the anchor on the record.

    Caller owns the transaction. Raises AnchorError with a stable code on any
    invalid input, missing configuration, RPC failure or receipt mismatch.
    """
    record = db.get(Record, record_id)
    if record is None:
        raise AnchorError("record_not_found", f"record {record_id!r} does not exist")
    if record.anchor_tx is not None:
        raise AnchorError("already_anchored", f"record {record_id} is already anchored")
    if record.status == "revoked" or db.get(Revocation, record_id) is not None:
        raise AnchorError("record_revoked", f"record {record_id} has been revoked")

    if not isinstance(tx_hash, str) or not TX_HASH_RE.match(tx_hash):
        raise AnchorError("invalid_tx_hash", "tx_hash must be a 0x-prefixed 32-byte hex string")
    normalized_tx = tx_hash.lower()
    if isinstance(block, bool) or not isinstance(block, int) or block < 0:
        raise AnchorError("invalid_block", "block must be a non-negative integer")
    if isinstance(chain_id, bool) or not isinstance(chain_id, int):
        raise AnchorError("chain_mismatch", "chain_id must be an integer")
    configured_chain = int(chain.get("chainId", 0))
    if chain_id != configured_chain:
        raise AnchorError(
            "chain_mismatch",
            f"chain_id {chain_id} does not match the configured chain {configured_chain}",
        )

    registry = str(chain.get("registry", "")).strip()
    if not ADDRESS_RE.match(registry):
        raise AnchorError(
            "registry_not_configured",
            "REGISTRY_ADDRESS (or web/config.json registry) is not configured",
        )

    if rpc is None:
        rpc = JsonRpcClient(str(chain.get("rpcUrl", "")))
    rpc_chain_id = _parse_quantity(rpc.call("eth_chainId", []), "chain id")
    if rpc_chain_id != configured_chain:
        raise AnchorError(
            "rpc_chain_mismatch",
            f"RPC is on chain {rpc_chain_id}, expected {configured_chain}",
        )

    receipt = rpc.call("eth_getTransactionReceipt", [normalized_tx])
    if not isinstance(receipt, dict):
        raise AnchorError(
            "receipt_not_found",
            f"no receipt for transaction {normalized_tx}; it may still be pending",
        )
    status = _parse_quantity(receipt.get("status"), "transaction status")
    if status != 1:
        raise AnchorError("tx_failed", f"transaction {normalized_tx} failed on-chain")
    receipt_block = _parse_quantity(receipt.get("blockNumber"), "block number")
    if receipt_block != block:
        raise AnchorError(
            "block_mismatch",
            f"receipt block {receipt_block} does not match submitted block {block}",
        )
    receipt_to = receipt.get("to")
    if not isinstance(receipt_to, str) or receipt_to.lower() != registry.lower():
        raise AnchorError(
            "wrong_registry",
            "transaction did not call the configured SentinelRegistry contract",
        )
    record_hash = (record.record_hash or "").lower()
    if len(record_hash) != 64:
        raise AnchorError("anchor_event_not_found", "record has no 32-byte hash to anchor")
    issuer_address, timestamp = _find_anchor_event(
        receipt, registry=registry, record_hash=record_hash
    )
    anchored_at = format_ts(datetime.fromtimestamp(timestamp, UTC))

    record.anchor_tx = normalized_tx
    record.anchor_chain_id = configured_chain
    record.anchor_block = receipt_block
    record.anchored_at = anchored_at
    db.flush()
    write_audit(
        db,
        actor="issuer",
        action="record.anchored",
        ref=record_id,
        detail={
            "tx_hash": normalized_tx,
            "block": receipt_block,
            "chain_id": configured_chain,
            "issuer_address": issuer_address,
            "onchain_timestamp": timestamp,
            "record_hash": record_hash,
        },
        ts=utc_now_iso(_clock(now)),
    )
    db.flush()
    return record


__all__ = [
    "ADDRESS_RE",
    "ANCHORED_TOPIC",
    "CHAIN_CONFIG_KEYS",
    "DEFAULT_CHAIN_CONFIG",
    "TX_HASH_RE",
    "AnchorError",
    "JsonRpcClient",
    "anchor_record",
    "chain_config",
]
