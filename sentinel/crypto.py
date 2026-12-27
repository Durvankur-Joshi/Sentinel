"""Cryptographic helpers (spec section 8). Standard primitives only.

SHA-256 and ECDSA over P-256 (ES256). Python's `cryptography` signs DER;
WebCrypto (and therefore the browser verifier) expects raw 64-byte `r||s`.
`sign_es256` and `verify_es256` convert between the two forms so both
sides speak the same wire format.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import os
import re
from collections.abc import Mapping
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import (
    decode_dss_signature,
    encode_dss_signature,
)

from sentinel.canon import canon

_B64U_RE = re.compile(r"^[A-Za-z0-9_-]*$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
SALT_BYTES = 16
RAW_SIG_BYTES = 64
P256_COORD_BYTES = 32
P256_JWK_KEYS = ("kty", "crv", "x", "y")


def b64u(data: bytes) -> str:
    """Base64url without padding."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64u_decode(text: str) -> bytes:
    """Strictly decode unpadded base64url; reject malformed or non-canonical input."""
    if not isinstance(text, str) or not _B64U_RE.match(text) or len(text) % 4 == 1:
        raise ValueError("invalid base64url string")
    padded = text + "=" * (-len(text) % 4)
    try:
        raw = base64.b64decode(padded.encode("ascii"), altchars=b"-_", validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("invalid base64url string") from exc
    if b64u(raw) != text:
        raise ValueError("non-canonical base64url string")
    return raw


def sha256(data: bytes) -> bytes:
    """SHA-256 digest."""
    return hashlib.sha256(data).digest()


def sha256_hex(data: bytes) -> str:
    """Lowercase hex SHA-256 digest (used for artifact hashes and record hashes)."""
    return hashlib.sha256(data).hexdigest()


def make_disclosure(name: str, value: Any, *, salt: bytes | None = None) -> list[Any]:
    """Build a selective-disclosure triple `[salt, name, value]` (spec 8.2).

    `salt` is injectable for deterministic tests only; by default 16 random bytes.
    """
    if not isinstance(name, str) or not name:
        raise ValueError("disclosure name must be a non-empty string")
    if salt is None:
        salt = os.urandom(SALT_BYTES)
    if len(salt) != SALT_BYTES:
        raise ValueError(f"salt must be {SALT_BYTES} bytes")
    return [b64u(salt), name, value]


def digest_of(disclosure: list[Any]) -> str:
    """b64u(sha256(canon(disclosure))) — the value that goes into signed `_sd`."""
    return b64u(sha256(canon(disclosure)))


def sign_es256(private_key: ec.EllipticCurvePrivateKey, msg: bytes) -> str:
    """ES256-sign `msg` and return raw r||s as unpadded base64url."""
    der = private_key.sign(msg, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der)
    raw = r.to_bytes(P256_COORD_BYTES, "big") + s.to_bytes(P256_COORD_BYTES, "big")
    return b64u(raw)


def verify_es256(
    public_key: ec.EllipticCurvePublicKey, msg: bytes, signature: str
) -> bool:
    """Verify a raw r||s base64url ES256 signature. Never raises on bad input."""
    try:
        raw = b64u_decode(signature)
        if len(raw) != RAW_SIG_BYTES:
            return False
        r = int.from_bytes(raw[:P256_COORD_BYTES], "big")
        s = int.from_bytes(raw[P256_COORD_BYTES:], "big")
        der = encode_dss_signature(r, s)
        public_key.verify(der, msg, ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


def public_jwk(public_key: ec.EllipticCurvePublicKey) -> dict[str, str]:
    """Public JWK for a P-256 key (kty, crv, x, y)."""
    if not isinstance(public_key.curve, ec.SECP256R1):
        raise ValueError("only P-256 keys are supported")
    numbers = public_key.public_numbers()
    return {
        "kty": "EC",
        "crv": "P-256",
        "x": b64u(numbers.x.to_bytes(P256_COORD_BYTES, "big")),
        "y": b64u(numbers.y.to_bytes(P256_COORD_BYTES, "big")),
    }


def public_key_from_jwk(jwk: Mapping[str, Any]) -> ec.EllipticCurvePublicKey:
    """Reconstruct a P-256 public key from a JWK. Rejects other curves/members."""
    if not isinstance(jwk, Mapping):
        raise ValueError("JWK must be an object")
    if jwk.get("kty") != "EC" or jwk.get("crv") != "P-256":
        raise ValueError("JWK must be an EC P-256 key")
    try:
        x_raw = b64u_decode(jwk["x"])
        y_raw = b64u_decode(jwk["y"])
    except (KeyError, ValueError, TypeError) as exc:
        raise ValueError("JWK has invalid coordinates") from exc
    if len(x_raw) != P256_COORD_BYTES or len(y_raw) != P256_COORD_BYTES:
        raise ValueError("JWK coordinates must be 32 bytes")
    numbers = ec.EllipticCurvePublicNumbers(
        int.from_bytes(x_raw, "big"), int.from_bytes(y_raw, "big"), ec.SECP256R1()
    )
    try:
        return numbers.public_key()
    except ValueError as exc:
        raise ValueError("JWK does not describe a valid P-256 point") from exc


def kid_of_jwk(jwk: Mapping[str, Any]) -> str:
    """kid = b64u(sha256(canon(public_jwk)))[:16] (spec 8.4)."""
    return b64u(sha256(canon(dict(jwk))))[:16]


def kid_of(public_key: ec.EllipticCurvePublicKey) -> str:
    """Key id of a public key (fingerprint of its public JWK)."""
    return kid_of_jwk(public_jwk(public_key))
