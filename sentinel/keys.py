"""Key files and `python -m sentinel.keys init` (spec section 8.4).

`init` writes `issuer_p256.pem` (issuer service), `rings_sim_p256.pem`
(mock Rings log source) and `holder_p256.pem` (the prototype worker
wallet, used for `cnf` and holder binding signatures) into the keys
directory, mode 600 inside a 700 directory. Keys are git-ignored and must
never be committed.

Prototype key storage is plain unencrypted PEM on disk; production key
management is out of scope (spec section 2, non-goals). The backend plays
the holder wallet (stated openly in the README); a real deployment would
keep the holder key on the worker's device.
"""

from __future__ import annotations

import argparse
import os
import secrets
from dataclasses import dataclass
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from sentinel.config import HOLDER_KEY_FILE, ISSUER_KEY_FILE, RINGS_SIM_KEY_FILE, get_settings
from sentinel.crypto import kid_of

KEY_FILES = (ISSUER_KEY_FILE, RINGS_SIM_KEY_FILE, HOLDER_KEY_FILE)


@dataclass(frozen=True)
class KeyInitResult:
    """Outcome of ensuring one key file exists."""

    name: str
    path: Path
    kid: str
    created: bool


def generate_private_key() -> ec.EllipticCurvePrivateKey:
    """Generate a fresh P-256 private key."""
    return ec.generate_private_key(ec.SECP256R1())


def private_key_to_pem(private_key: ec.EllipticCurvePrivateKey) -> bytes:
    """Serialise a private key as unencrypted PKCS#8 PEM."""
    return private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )


def public_key_to_pem(public_key: ec.EllipticCurvePublicKey) -> bytes:
    """Serialise a public key as SubjectPublicKeyInfo PEM."""
    return public_key.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )


def load_private_key(path: str | os.PathLike[str]) -> ec.EllipticCurvePrivateKey:
    """Load an unencrypted P-256 private key PEM; fail loudly if missing or wrong type."""
    key_path = Path(path)
    try:
        data = key_path.read_bytes()
    except OSError as exc:
        raise FileNotFoundError(
            f"key file not found: {key_path} (run `python -m sentinel.keys init`)"
        ) from exc
    key = serialization.load_pem_private_key(data, password=None)
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(
        key.curve, ec.SECP256R1
    ):
        raise ValueError(f"{key_path} is not an unencrypted P-256 private key")
    return key


def _write_key_file(path: Path, key: ec.EllipticCurvePrivateKey) -> None:
    """Atomically write `key` to `path` with mode 600 (directory 700)."""
    parent = path.parent
    if not parent.exists():
        parent.mkdir(parents=True, mode=0o700)
    os.chmod(parent, 0o700)
    tmp_path = parent / f".{path.name}.{secrets.token_hex(4)}.tmp"
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(private_key_to_pem(key))
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    os.chmod(path, 0o600)


def ensure_keypair(path: Path, *, force: bool = False) -> KeyInitResult:
    """Create a P-256 key file if absent; keep an existing one unless `force`."""
    if path.exists() and not force:
        kid = kid_of(load_private_key(path).public_key())
        return KeyInitResult(name=path.name, path=path, kid=kid, created=False)
    key = generate_private_key()
    _write_key_file(path, key)
    kid = kid_of(key.public_key())
    return KeyInitResult(name=path.name, path=path, kid=kid, created=True)


def init_keys(keys_dir: str | os.PathLike[str], *, force: bool = False) -> list[KeyInitResult]:
    """Ensure the issuer key and the mock Rings signer key exist under `keys_dir`."""
    directory = Path(keys_dir)
    return [ensure_keypair(directory / name, force=force) for name in KEY_FILES]


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: `python -m sentinel.keys init [--force] [--keys-dir DIR]`."""
    parser = argparse.ArgumentParser(
        prog="python -m sentinel.keys",
        description="Sentinel key management (synthetic demo keys only).",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    init_parser = subparsers.add_parser(
        "init", help="create the issuer key and mock Rings signer key (mode 600)"
    )
    init_parser.add_argument(
        "--force", action="store_true", help="overwrite existing key files"
    )
    init_parser.add_argument(
        "--keys-dir", default=None, help="override SENTINEL_KEYS_DIR"
    )
    args = parser.parse_args(argv)

    if args.command != "init":  # pragma: no cover - argparse enforces choices
        parser.error(f"unknown command: {args.command}")

    keys_dir = Path(args.keys_dir) if args.keys_dir else get_settings().keys_dir
    for result in init_keys(keys_dir, force=args.force):
        state = "created" if result.created else "kept existing"
        print(f"{result.name}: {state} {result.path} (kid={result.kid})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
