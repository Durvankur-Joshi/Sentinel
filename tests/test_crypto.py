"""Crypto helper tests: base64url, SHA-256, ES256 DER<->raw, JWK, disclosures."""

from __future__ import annotations

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from sentinel.canon import canon
from sentinel.crypto import (
    b64u,
    b64u_decode,
    digest_of,
    kid_of,
    kid_of_jwk,
    make_disclosure,
    public_jwk,
    public_key_from_jwk,
    sha256,
    sha256_hex,
    sign_es256,
    verify_es256,
)
from sentinel.keys import generate_private_key

MESSAGE = canon({"record_id": "r_1", "note": "नमस्ते", "n": 3})


@pytest.fixture(scope="module")
def private_key() -> ec.EllipticCurvePrivateKey:
    return generate_private_key()


@pytest.fixture(scope="module")
def public_key(private_key: ec.EllipticCurvePrivateKey) -> ec.EllipticCurvePublicKey:
    return private_key.public_key()


def test_b64u_roundtrip() -> None:
    for raw in (b"", b"\x00", b"\xff\xfe\xfd", bytes(range(256))):
        encoded = b64u(raw)
        assert "=" not in encoded
        assert b64u_decode(encoded) == raw


@pytest.mark.parametrize("bad", ["a+b/", "abc=", "a", "!!!!", "AB", "AA A", "é"])
def test_b64u_decode_rejects_invalid(bad: str) -> None:
    with pytest.raises(ValueError):
        b64u_decode(bad)


def test_sha256_known_value() -> None:
    expected = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    assert sha256(b"abc").hex() == expected
    assert sha256_hex(b"abc") == expected


def test_sign_verify_roundtrip(
    private_key: ec.EllipticCurvePrivateKey, public_key: ec.EllipticCurvePublicKey
) -> None:
    signature = sign_es256(private_key, MESSAGE)
    assert len(b64u_decode(signature)) == 64
    assert verify_es256(public_key, MESSAGE, signature)


def test_signature_is_raw_rs_and_converts_back_to_der(
    private_key: ec.EllipticCurvePrivateKey, public_key: ec.EllipticCurvePublicKey
) -> None:
    raw = b64u_decode(sign_es256(private_key, MESSAGE))
    r = int.from_bytes(raw[:32], "big")
    s = int.from_bytes(raw[32:], "big")
    der = encode_dss_signature(r, s)
    # The DER form must verify with the raw cryptography primitive directly.
    public_key.verify(der, MESSAGE, ec.ECDSA(hashes.SHA256()))


def test_verify_rejects_tampered_message(
    private_key: ec.EllipticCurvePrivateKey, public_key: ec.EllipticCurvePublicKey
) -> None:
    signature = sign_es256(private_key, MESSAGE)
    assert not verify_es256(public_key, MESSAGE + b" ", signature)
    assert not verify_es256(public_key, canon({"n": 4}), signature)


def test_verify_rejects_wrong_key(
    private_key: ec.EllipticCurvePrivateKey,
) -> None:
    signature = sign_es256(private_key, MESSAGE)
    assert not verify_es256(generate_private_key().public_key(), MESSAGE, signature)


def test_verify_rejects_tampered_signature_bytes(
    private_key: ec.EllipticCurvePrivateKey, public_key: ec.EllipticCurvePublicKey
) -> None:
    raw = bytearray(b64u_decode(sign_es256(private_key, MESSAGE)))
    raw[0] ^= 0x01
    assert not verify_es256(public_key, MESSAGE, b64u(bytes(raw)))


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "not-base64!!",
        b64u(b"short"),
        b64u(b"\x00" * 65),
        "A" * 85 + "B",  # 64 bytes but non-canonical trailing bits
        "abc=",
    ],
)
def test_verify_rejects_malformed_signatures(
    public_key: ec.EllipticCurvePublicKey, bad: str
) -> None:
    assert not verify_es256(public_key, MESSAGE, bad)


def test_public_jwk_shape(public_key: ec.EllipticCurvePublicKey) -> None:
    jwk = public_jwk(public_key)
    assert set(jwk) == {"kty", "crv", "x", "y"}
    assert jwk["kty"] == "EC"
    assert jwk["crv"] == "P-256"
    assert len(b64u_decode(jwk["x"])) == 32
    assert len(b64u_decode(jwk["y"])) == 32


def test_public_key_from_jwk_roundtrip(public_key: ec.EllipticCurvePublicKey) -> None:
    jwk = public_jwk(public_key)
    restored = public_key_from_jwk(jwk)
    assert public_jwk(restored) == jwk


@pytest.mark.parametrize(
    "jwk",
    [
        {"kty": "RSA", "crv": "P-256", "x": "AA", "y": "AA"},
        {"kty": "EC", "crv": "P-384", "x": "AA", "y": "AA"},
        {"kty": "EC", "crv": "P-256", "x": "AA"},
        {"kty": "EC", "crv": "P-256", "x": b64u(b"\x00" * 32), "y": b64u(b"\x00" * 32)},
        {"kty": "EC", "crv": "P-256", "x": b64u(b"\x01" * 31), "y": b64u(b"\x01" * 32)},
        "not a jwk",
    ],
)
def test_public_key_from_jwk_rejects_invalid(jwk: object) -> None:
    with pytest.raises(ValueError):
        public_key_from_jwk(jwk)  # type: ignore[arg-type]


def test_kid_is_first_16_chars_of_jwk_fingerprint(public_key: ec.EllipticCurvePublicKey) -> None:
    jwk = public_jwk(public_key)
    expected = b64u(sha256(canon(jwk)))[:16]
    assert kid_of_jwk(jwk) == expected
    assert kid_of(public_key) == expected
    assert len(expected) == 16


def test_make_disclosure_default_shape() -> None:
    disclosure = make_disclosure("college", "Synthetic Institute")
    assert len(disclosure) == 3
    assert disclosure[1] == "college"
    assert disclosure[2] == "Synthetic Institute"
    assert len(b64u_decode(disclosure[0])) == 16
    assert len(digest_of(disclosure)) == 43  # unpadded base64url of 32 bytes


def test_disclosure_digest_changes_with_value_or_salt() -> None:
    salt = bytes(range(16))
    base = make_disclosure("college", "Synthetic Institute", salt=salt)
    same = make_disclosure("college", "Synthetic Institute", salt=salt)
    other_value = make_disclosure("college", "Other College", salt=salt)
    other_salt = make_disclosure("college", "Synthetic Institute", salt=bytes(16))
    assert digest_of(base) == digest_of(same)
    assert digest_of(base) != digest_of(other_value)
    assert digest_of(base) != digest_of(other_salt)


def test_disclosure_accepts_hindi_nested_value() -> None:
    disclosure = make_disclosure("skills", [{"tag": "डेटा सफाई", "level": "Advanced"}])
    assert len(digest_of(disclosure)) == 43


def test_make_disclosure_rejects_bad_inputs() -> None:
    with pytest.raises(ValueError):
        make_disclosure("", "x")
    with pytest.raises(ValueError):
        make_disclosure("name", "x", salt=b"too short")
