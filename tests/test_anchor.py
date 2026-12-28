"""Anchor tests: receipt verification, event parsing and chain config precedence."""

from __future__ import annotations

import json
import urllib.error
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from sentinel.anchor import (
    ANCHORED_TOPIC,
    TX_HASH_RE,
    AnchorError,
    JsonRpcClient,
    anchor_record,
    chain_config,
)
from sentinel.config import HOLDER_KEY_FILE, ISSUER_KEY_FILE, Settings
from sentinel.features import format_ts
from sentinel.generator.mock_signer import MockRingsSigner
from sentinel.issuer import build_record, revoke_record
from sentinel.keys import load_private_key
from sentinel.models import AuditLog, Record
from tests.helpers import validation_for_persona

T0 = datetime(2026, 12, 26, 10, 0, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=UTC)
REGISTRY = "0x" + "ab" * 20
TX_HASH = "0x" + "1a" * 32
ISSUER_ADDRESS = "0x" + "cd" * 20
BLOCK = 16
EVENT_TIMESTAMP = 1766817600
CHAIN = {
    "chainId": 11155111,
    "rpcUrl": "https://rpc.example.invalid",
    "registry": REGISTRY,
    "explorer": "https://sepolia.etherscan.io",
}


class FakeRpc:
    """In-memory JSON-RPC stand-in; records calls so tests can assert what was read."""

    def __init__(
        self,
        *,
        chain_id: str = "0xaa36a7",
        receipt: dict[str, Any] | None = None,
        receipt_raw: Any = ...,
    ) -> None:
        self.chain_id = chain_id
        self.receipt = receipt
        self.receipt_raw = receipt_raw
        self.calls: list[tuple[str, list[Any]]] = []

    def call(self, method: str, params: list[Any]) -> Any:
        self.calls.append((method, params))
        if method == "eth_chainId":
            return self.chain_id
        if method == "eth_getTransactionReceipt":
            if self.receipt_raw is not ...:
                return self.receipt_raw
            return self.receipt
        raise AssertionError(f"unexpected RPC method {method}")


def _log(
    record_hash: str,
    *,
    address: str = REGISTRY,
    topic0: str = ANCHORED_TOPIC,
    hash_topic: str | None = None,
    issuer_topic: str | None = None,
    data: Any = None,
) -> dict[str, Any]:
    padded_hash = hash_topic if hash_topic is not None else "0x" + record_hash
    padded_issuer = (
        issuer_topic if issuer_topic is not None else "0x" + "0" * 24 + ISSUER_ADDRESS[2:]
    )
    if data is None:
        data = "0x" + EVENT_TIMESTAMP.to_bytes(32, "big").hex()
    return {
        "address": address,
        "topics": [topic0, padded_hash, padded_issuer],
        "data": data,
    }


def _receipt(
    record_hash: str,
    *,
    status: str = "0x1",
    block: str = hex(BLOCK),
    to: str = REGISTRY,
    logs: list[Any] | None = None,
) -> dict[str, Any]:
    return {
        "status": status,
        "blockNumber": block,
        "to": to,
        "logs": [_log(record_hash)] if logs is None else logs,
    }


def _issue(session: Session, keys_dir: Path, signer: MockRingsSigner) -> Record:
    validation = validation_for_persona(
        session, signer, "genuine", 7, consent_now=T0, now=NOW
    )
    assert validation.status == "verified"
    settings = Settings(_env_file=None, sentinel_keys_dir=str(keys_dir))
    return build_record(
        session,
        validation_id=validation.id,
        issuer_key=load_private_key(keys_dir / ISSUER_KEY_FILE),
        holder_key=load_private_key(keys_dir / HOLDER_KEY_FILE),
        settings=settings,
        now=NOW,
    )


def _anchor(
    session: Session,
    record: Record,
    rpc: Any,
    *,
    tx_hash: str = TX_HASH,
    block: int = BLOCK,
    chain_id: int = 11155111,
    chain: dict[str, Any] | None = None,
) -> Record:
    return anchor_record(
        session,
        record.id,
        tx_hash=tx_hash,
        block=block,
        chain_id=chain_id,
        chain=CHAIN if chain is None else chain,
        rpc=rpc,
    )


def _code(exc: pytest.ExceptionInfo[AnchorError]) -> str:
    return exc.value.code


def test_valid_receipt_anchors_record_and_writes_audit(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> None:
    record = _issue(session, keys_dir, signer)
    assert record.record_hash is not None
    rpc = FakeRpc(receipt=_receipt(record.record_hash))

    anchored = _anchor(session, record, rpc)

    assert anchored.anchor_tx == TX_HASH
    assert anchored.anchor_chain_id == 11155111
    assert anchored.anchor_block == BLOCK
    assert anchored.anchored_at == format_ts(datetime.fromtimestamp(EVENT_TIMESTAMP, UTC))
    assert rpc.calls == [
        ("eth_chainId", []),
        ("eth_getTransactionReceipt", [TX_HASH]),
    ]
    audit = session.scalars(
        select(AuditLog).where(AuditLog.action == "record.anchored")
    ).one()
    assert audit.actor == "issuer"
    assert audit.ref == record.id
    assert audit.detail == {
        "tx_hash": TX_HASH,
        "block": BLOCK,
        "chain_id": 11155111,
        "issuer_address": ISSUER_ADDRESS,
        "onchain_timestamp": EVENT_TIMESTAMP,
        "record_hash": record.record_hash.lower(),
    }


def test_uppercase_tx_hash_is_normalized(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> None:
    record = _issue(session, keys_dir, signer)
    rpc = FakeRpc(receipt=_receipt(record.record_hash))
    anchored = _anchor(session, record, rpc, tx_hash="0x" + "1A" * 32)
    assert anchored.anchor_tx == TX_HASH
    assert rpc.calls[-1][1] == [TX_HASH]


def test_unrelated_log_is_skipped_before_matching_event(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> None:
    record = _issue(session, keys_dir, signer)
    logs = [
        {"address": "0x" + "99" * 20, "topics": [ANCHORED_TOPIC] * 3, "data": "0x01"},
        _log(record.record_hash),
    ]
    rpc = FakeRpc(receipt=_receipt(record.record_hash, logs=logs))
    anchored = _anchor(session, record, rpc)
    assert anchored.anchored_at is not None


@pytest.mark.parametrize("tx_hash", ["0x1234", "not-a-hash", "11" * 32, "0x" + "zz" * 32])
def test_random_or_malformed_tx_hash_is_rejected(
    session: Session, signer: MockRingsSigner, keys_dir: Path, tx_hash: str
) -> None:
    record = _issue(session, keys_dir, signer)
    rpc = FakeRpc(receipt=_receipt(record.record_hash))
    with pytest.raises(AnchorError) as exc:
        _anchor(session, record, rpc, tx_hash=tx_hash)
    assert _code(exc) == "invalid_tx_hash"
    assert rpc.calls == []
    assert record.anchor_tx is None


@pytest.mark.parametrize(
    ("override", "expected"),
    [
        ({"record_id": "r_missing"}, "record_not_found"),
    ],
)
def test_unknown_record_is_rejected(
    session: Session,
    signer: MockRingsSigner,
    keys_dir: Path,
    override: dict[str, str],
    expected: str,
) -> None:
    record = _issue(session, keys_dir, signer)
    rpc = FakeRpc(receipt=_receipt(record.record_hash))
    with pytest.raises(AnchorError) as exc:
        anchor_record(
            session,
            override["record_id"],
            tx_hash=TX_HASH,
            block=BLOCK,
            chain_id=11155111,
            chain=CHAIN,
            rpc=rpc,
        )
    assert _code(exc) == expected
    assert rpc.calls == []


def test_revoked_record_cannot_be_anchored(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> None:
    record = _issue(session, keys_dir, signer)
    revoke_record(session, record.id, reason="issued in error", now=NOW)
    rpc = FakeRpc(receipt=_receipt(record.record_hash))
    with pytest.raises(AnchorError) as exc:
        _anchor(session, record, rpc)
    assert _code(exc) == "record_revoked"
    assert rpc.calls == []


def test_second_anchor_is_rejected(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> None:
    record = _issue(session, keys_dir, signer)
    _anchor(session, record, FakeRpc(receipt=_receipt(record.record_hash)))
    with pytest.raises(AnchorError) as exc:
        _anchor(session, record, FakeRpc(receipt=_receipt(record.record_hash)))
    assert _code(exc) == "already_anchored"


def test_block_and_chain_id_input_validation(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> None:
    record = _issue(session, keys_dir, signer)
    rpc = FakeRpc(receipt=_receipt(record.record_hash))

    with pytest.raises(AnchorError) as exc:
        _anchor(session, record, rpc, block=-1)
    assert _code(exc) == "invalid_block"
    with pytest.raises(AnchorError) as exc:
        _anchor(session, record, rpc, block=True)  # type: ignore[arg-type]
    assert _code(exc) == "invalid_block"
    with pytest.raises(AnchorError) as exc:
        _anchor(session, record, rpc, chain_id=1)
    assert _code(exc) == "chain_mismatch"
    with pytest.raises(AnchorError) as exc:
        _anchor(session, record, rpc, chain_id=True)  # type: ignore[arg-type]
    assert _code(exc) == "chain_mismatch"
    assert rpc.calls == []


def test_missing_registry_and_rpc_configuration_errors(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> None:
    record = _issue(session, keys_dir, signer)
    no_registry = {**CHAIN, "registry": "  "}
    with pytest.raises(AnchorError) as exc:
        _anchor(session, record, FakeRpc(), chain=no_registry)
    assert _code(exc) == "registry_not_configured"

    no_rpc = {**CHAIN, "rpcUrl": ""}
    with pytest.raises(AnchorError) as exc:
        anchor_record(
            session,
            record.id,
            tx_hash=TX_HASH,
            block=BLOCK,
            chain_id=11155111,
            chain=no_rpc,
        )
    assert _code(exc) == "rpc_not_configured"


def test_rpc_chain_id_mismatch_is_rejected(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> None:
    record = _issue(session, keys_dir, signer)
    rpc = FakeRpc(chain_id="0x1", receipt=_receipt(record.record_hash))
    with pytest.raises(AnchorError) as exc:
        _anchor(session, record, rpc)
    assert _code(exc) == "rpc_chain_mismatch"
    assert [call[0] for call in rpc.calls] == ["eth_chainId"]


@pytest.mark.parametrize(
    ("rpc_kwargs", "expected"),
    [
        ({"receipt_raw": None}, "receipt_not_found"),
        ({"receipt_raw": ["not", "an", "object"]}, "receipt_not_found"),
        ({"receipt": _receipt("0" * 64, status="0x0")}, "tx_failed"),
        ({"receipt": _receipt("0" * 64, block="0x11")}, "block_mismatch"),
        ({"receipt": _receipt("0" * 64, to="0x" + "99" * 20)}, "wrong_registry"),
    ],
)
def test_receipt_mismatches_are_rejected(
    session: Session,
    signer: MockRingsSigner,
    keys_dir: Path,
    rpc_kwargs: dict[str, Any],
    expected: str,
) -> None:
    record = _issue(session, keys_dir, signer)
    # Replace the receipt's record hash with the real one for non-hash failures.
    if rpc_kwargs.get("receipt") and expected != "block_mismatch":
        rpc_kwargs["receipt"] = _receipt(
            record.record_hash,
            status=rpc_kwargs["receipt"]["status"],
            block=rpc_kwargs["receipt"]["blockNumber"],
            to=rpc_kwargs["receipt"]["to"],
        )
    elif expected == "block_mismatch":
        rpc_kwargs["receipt"] = _receipt(record.record_hash, block="0x11")
    rpc = FakeRpc(**rpc_kwargs)
    with pytest.raises(AnchorError) as exc:
        _anchor(session, record, rpc)
    assert _code(exc) == expected
    assert record.anchor_tx is None


def test_wrong_event_or_malformed_event_data_is_rejected(
    session: Session, signer: MockRingsSigner, keys_dir: Path
) -> None:
    record = _issue(session, keys_dir, signer)
    h = record.record_hash

    bad_receipts = [
        _receipt(h, logs=[]),
        _receipt(h, logs=[_log(h, address="0x" + "99" * 20)]),
        _receipt(h, logs=[_log(h, topic0="0x" + "00" * 32)]),
        _receipt(h, logs=[_log("f" * 64)]),
        _receipt(h, logs=[_log(h, issuer_topic="0x1234")]),
        _receipt(h, logs=[_log(h, data="0x")]),
        _receipt(h, logs=[_log(h, data="0xnothex")]),
        _receipt(h, logs=[_log(h, data="0x" + "00" * 32)]),
        _receipt(h, logs=[{"address": REGISTRY, "topics": "nope"}]),
        _receipt(h, logs=["not-a-log"]),
        {"status": "0x1", "blockNumber": hex(BLOCK), "to": REGISTRY},
    ]
    for receipt in bad_receipts:
        with pytest.raises(AnchorError) as exc:
            _anchor(session, record, FakeRpc(receipt=receipt))
        assert _code(exc) == "anchor_event_not_found"
        assert record.anchor_tx is None


def test_json_rpc_client_error_mapping() -> None:
    def run(transport: Any) -> Any:
        client = JsonRpcClient("https://rpc.example.invalid", transport=transport)
        return client.call("eth_chainId", [])

    with pytest.raises(AnchorError) as exc:
        run(lambda url, data, timeout: b"not json")
    assert _code(exc) == "rpc_error"

    with pytest.raises(AnchorError) as exc:
        run(
            lambda url, data, timeout: json.dumps(
                {"jsonrpc": "2.0", "id": 1, "error": {"message": "boom"}}
            ).encode()
        )
    assert _code(exc) == "rpc_error"
    assert "boom" in str(exc.value)

    with pytest.raises(AnchorError) as exc:
        run(lambda url, data, timeout: json.dumps({"jsonrpc": "2.0", "id": 1}).encode())
    assert _code(exc) == "rpc_error"

    with pytest.raises(AnchorError) as exc:
        run(lambda url, data, timeout: json.dumps([1, 2]).encode())
    assert _code(exc) == "rpc_error"

    def timeout_transport(url: str, data: bytes, timeout: float) -> bytes:
        raise TimeoutError("timed out")

    with pytest.raises(AnchorError) as exc:
        run(timeout_transport)
    assert _code(exc) == "rpc_unavailable"

    def url_transport(url: str, data: bytes, timeout: float) -> bytes:
        raise urllib.error.URLError("down")

    with pytest.raises(AnchorError) as exc:
        run(url_transport)
    assert _code(exc) == "rpc_unavailable"

    client = JsonRpcClient("", transport=lambda url, data, timeout: b"{}")
    with pytest.raises(AnchorError) as exc:
        client.call("eth_chainId", [])
    assert _code(exc) == "rpc_not_configured"

    ok = JsonRpcClient(
        "https://rpc.example.invalid",
        transport=lambda url, data, timeout: json.dumps(
            {"jsonrpc": "2.0", "id": 1, "result": "0xaa36a7"}
        ).encode(),
    )
    assert ok.call("eth_chainId", []) == "0xaa36a7"


def test_tx_hash_regex_matches_32_byte_hex() -> None:
    assert TX_HASH_RE.match(TX_HASH)
    assert not TX_HASH_RE.match(TX_HASH[:-2])


def test_chain_config_file_and_env_precedence(tmp_path: Path) -> None:
    web_dir = tmp_path / "web"
    web_dir.mkdir()
    (web_dir / "config.json").write_text(
        json.dumps(
            {
                "chainId": 11155111,
                "rpcUrl": "https://file-rpc.example",
                "registry": REGISTRY,
                "explorer": "https://sepolia.etherscan.io/",
            }
        ),
        encoding="utf-8",
    )

    from_file = chain_config(Settings(_env_file=None), web_dir)
    assert from_file == {
        "chainId": 11155111,
        "rpcUrl": "https://file-rpc.example",
        "registry": REGISTRY,
        "explorer": "https://sepolia.etherscan.io",
    }

    overridden = chain_config(
        Settings(
            _env_file=None,
            chain_id=17000,
            sepolia_rpc_url="https://env-rpc.example",
            registry_address="0x" + "ef" * 20,
            explorer_url="https://holesky.etherscan.io/",
        ),
        web_dir,
    )
    assert overridden == {
        "chainId": 17000,
        "rpcUrl": "https://env-rpc.example",
        "registry": "0x" + "ef" * 20,
        "explorer": "https://holesky.etherscan.io",
    }

    # Explicit empty env placeholders must not wipe values from config.json.
    blank_env = chain_config(
        Settings(_env_file=None, sepolia_rpc_url="", registry_address="", explorer_url=""),
        web_dir,
    )
    assert blank_env["rpcUrl"] == "https://file-rpc.example"
    assert blank_env["registry"] == REGISTRY


def test_chain_config_defaults_and_invalid_files(tmp_path: Path) -> None:
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    assert chain_config(Settings(_env_file=None), empty_dir) == {
        "chainId": 11155111,
        "rpcUrl": "",
        "registry": "",
        "explorer": "https://sepolia.etherscan.io",
    }

    bad_json = tmp_path / "badjson"
    bad_json.mkdir()
    (bad_json / "config.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(AnchorError) as exc:
        chain_config(Settings(_env_file=None), bad_json)
    assert _code(exc) == "invalid_chain_config"

    bad_id = tmp_path / "badid"
    bad_id.mkdir()
    (bad_id / "config.json").write_text(json.dumps({"chainId": "nope"}), encoding="utf-8")
    with pytest.raises(AnchorError) as exc:
        chain_config(Settings(_env_file=None), bad_id)
    assert _code(exc) == "invalid_chain_config"

    bad_url = tmp_path / "badurl"
    bad_url.mkdir()
    (bad_url / "config.json").write_text(json.dumps({"rpcUrl": 42}), encoding="utf-8")
    with pytest.raises(AnchorError) as exc:
        chain_config(Settings(_env_file=None), bad_url)
    assert _code(exc) == "invalid_chain_config"
