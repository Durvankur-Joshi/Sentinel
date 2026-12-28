"""Key file tests: init creates mode-600 keys, keeps existing ones, CLI works."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519

from sentinel.crypto import kid_of
from sentinel.keys import init_keys, load_private_key


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_init_creates_three_keys_with_mode_600(tmp_path: Path) -> None:
    keys_dir = tmp_path / "keys"
    results = init_keys(keys_dir)
    assert {result.name for result in results} == {
        "issuer_p256.pem",
        "rings_sim_p256.pem",
        "holder_p256.pem",
    }
    assert all(result.created for result in results)
    assert _mode(keys_dir) == 0o700
    for result in results:
        assert result.path.exists()
        assert _mode(result.path) == 0o600
        assert result.kid == kid_of(load_private_key(result.path).public_key())
        assert len(result.kid) == 16
        assert "-----BEGIN PRIVATE KEY-----" in result.path.read_text(encoding="ascii")
    assert results[0].kid != results[1].kid


def test_init_keeps_existing_keys_without_force(tmp_path: Path) -> None:
    first = init_keys(tmp_path)
    before = {result.name: result.path.read_bytes() for result in first}
    second = init_keys(tmp_path)
    assert all(not result.created for result in second)
    assert all(result.path.read_bytes() == before[result.name] for result in second)
    assert all(
        result.kid == first_kid.kid for result, first_kid in zip(second, first, strict=True)
    )


def test_init_force_overwrites(tmp_path: Path) -> None:
    first = init_keys(tmp_path)
    before = {result.name: result.path.read_bytes() for result in first}
    forced = init_keys(tmp_path, force=True)
    assert all(result.created for result in forced)
    assert all(result.path.read_bytes() != before[result.name] for result in forced)
    assert all(_mode(result.path) == 0o600 for result in forced)


def test_cli_init_uses_env_keys_dir(tmp_path: Path) -> None:
    env = dict(os.environ, SENTINEL_KEYS_DIR=str(tmp_path / "cli_keys"))
    proc = subprocess.run(
        [sys.executable, "-m", "sentinel.keys", "init"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "issuer_p256.pem" in proc.stdout
    assert "rings_sim_p256.pem" in proc.stdout
    assert "holder_p256.pem" in proc.stdout
    assert "kid=" in proc.stdout
    for name in ("issuer_p256.pem", "rings_sim_p256.pem", "holder_p256.pem"):
        path = tmp_path / "cli_keys" / name
        assert path.exists()
        assert _mode(path) == 0o600
    # Running again keeps the keys.
    second = subprocess.run(
        [sys.executable, "-m", "sentinel.keys", "init"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert second.stdout.count("kept existing") == 3


def test_load_private_key_missing_mentions_init(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="sentinel.keys init"):
        load_private_key(tmp_path / "missing.pem")


def test_load_private_key_rejects_non_p256_key(tmp_path: Path) -> None:
    key = ed25519.Ed25519PrivateKey.generate()
    path = tmp_path / "ed25519.pem"
    path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    with pytest.raises(ValueError):
        load_private_key(path)
