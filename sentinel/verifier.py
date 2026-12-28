"""Offline verification of a presentation (spec 9.5, steps 1-5).

This is the Python mirror of the browser verifier: the employer's page runs
the same steps in JavaScript (WebCrypto), and this module exists so tests
can assert every failure mode. Step 6 (the on-chain row) arrives in D4; a
presentation with no anchor information simply has no chain step yet.

The verifier never trusts hints from the body: the status is recomputed
from the issuer key, the signatures, the digests and the clock. What a
signature and (later) an anchor prove is integrity, issuer and time - not
skill or authorship; the verifier's report says so explicitly.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from sentinel.canon import canon
from sentinel.crypto import digest_of, public_key_from_jwk, verify_es256
from sentinel.features import parse_ts
from sentinel.presenter import binding_message, digest_of_disclosures


class VerifyStep(BaseModel):
    """One named check with a pass/fail flag and a plain-word detail."""

    model_config = ConfigDict(extra="forbid")

    name: str
    ok: bool
    detail: str


class VerifyReport(BaseModel):
    """Everything the verifier page shows, decided by code from the body alone."""

    model_config = ConfigDict(extra="forbid")

    valid: bool
    steps: list[VerifyStep]
    record_id: str | None
    audience: str | None
    revealed: dict[str, Any]
    hidden_digest_count: int
    note: str


def _now(now: datetime | None) -> datetime:
    current = now if now is not None else datetime.now(UTC)
    if current.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    return current


def verify_presentation(
    body: dict[str, Any],
    *,
    issuer_keys: dict[str, dict[str, Any]],
    now: datetime | None = None,
    revoked_record_ids: set[str] | None = None,
) -> VerifyReport:
    """Run steps 1-5 of spec 9.5 against a presentation body.

    `issuer_keys` maps kid -> public JWK (from `/.well-known/issuer.json`).
    `revoked_record_ids` is the live off-chain revocation list.
    """
    current = _now(now)
    revoked = revoked_record_ids or set()
    steps: list[VerifyStep] = []

    record = body.get("record")
    if not isinstance(record, dict):
        return VerifyReport(
            valid=False,
            steps=[VerifyStep(name="shape", ok=False, detail="presentation is malformed")],
            record_id=None,
            audience=None,
            revealed={},
            hidden_digest_count=0,
            note="This is not a well-formed presentation.",
        )
    payload = record.get("payload")
    signature = record.get("signature")
    disclosures = body.get("disclosures")
    binding = body.get("binding")
    if not isinstance(payload, dict) or not isinstance(signature, str):
        return VerifyReport(
            valid=False,
            steps=[VerifyStep(name="shape", ok=False, detail="presentation is malformed")],
            record_id=None,
            audience=None,
            revealed={},
            hidden_digest_count=0,
            note="This is not a well-formed presentation.",
        )
    if not isinstance(disclosures, list) or not isinstance(binding, dict):
        return VerifyReport(
            valid=False,
            steps=[VerifyStep(name="shape", ok=False, detail="presentation is malformed")],
            record_id=str(payload.get("record_id")),
            audience=None,
            revealed={},
            hidden_digest_count=0,
            note="This is not a well-formed presentation.",
        )

    record_id = str(payload.get("record_id"))
    audience = binding.get("aud")
    revealed: dict[str, Any] = {}
    for disclosure in disclosures:
        if (
            isinstance(disclosure, list)
            and len(disclosure) == 3
            and isinstance(disclosure[1], str)
        ):
            revealed[disclosure[1]] = disclosure[2]
    sd = payload.get("_sd")
    hidden_digest_count = len(sd) - len(disclosures) if isinstance(sd, list) else 0

    # Step 1: issuer key found by kid.
    kid = payload.get("kid")
    jwk = issuer_keys.get(str(kid)) if kid is not None else None
    steps.append(
        VerifyStep(
            name="issuer_key",
            ok=jwk is not None,
            detail=f"issuer key {kid!r} found" if jwk is not None else "Unknown issuer",
        )
    )

    # Step 2: issuer signature over the canonical payload.
    signature_ok = False
    if jwk is not None:
        try:
            signature_ok = verify_es256(
                public_key_from_jwk(jwk), canon(payload), signature
            )
        except (ValueError, TypeError):
            signature_ok = False
    steps.append(
        VerifyStep(
            name="issuer_signature",
            ok=signature_ok,
            detail=(
                "signature by the issuer matches this payload"
                if signature_ok
                else "Record has been edited or is not from this issuer"
            ),
        )
    )

    # Step 3: record expiry and the off-chain revocation list.
    expired = False
    expires_at = payload.get("expires_at")
    if isinstance(expires_at, str):
        try:
            expired = parse_ts(expires_at) <= current
        except ValueError:
            expired = True
    else:
        expired = True
    steps.append(
        VerifyStep(
            name="record_expiry",
            ok=not expired,
            detail="record has expired" if expired else "record is within its lifetime",
        )
    )
    is_revoked = record_id in revoked
    steps.append(
        VerifyStep(
            name="revocation",
            ok=not is_revoked,
            detail="record has been revoked" if is_revoked else "record is not revoked",
        )
    )

    # Step 4: every revealed disclosure's digest is in the signed _sd.
    sd_list = sd if isinstance(sd, list) else []
    bad_digests: list[str] = []
    for disclosure in disclosures:
        if isinstance(disclosure, list) and len(disclosure) == 3:
            if digest_of(disclosure) not in sd_list:
                bad_digests.append(str(disclosure[1]))
    steps.append(
        VerifyStep(
            name="disclosures",
            ok=not bad_digests,
            detail=(
                "each revealed value matches a digest in the signed record"
                if not bad_digests
                else "Revealed value does not match the record: "
                + ", ".join(bad_digests)
            ),
        )
    )

    # Step 5: holder binding - audience, time window, sdh and holder signature.
    binding_ok = False
    binding_detail = "Presentation not valid for this audience / expired"
    if all(
        isinstance(binding.get(key), (str, int)) for key in ("aud", "nonce", "sdh", "sig")
    ) and all(
        key in binding for key in ("iat", "exp", "record_id")
    ):
        try:
            iat = int(binding["iat"])
            exp = int(binding["exp"])
            if not isinstance(binding["iat"], int) or not isinstance(binding["exp"], int):
                raise ValueError("iat and exp must be integers")
            if binding["record_id"] != record_id:
                binding_detail = "binding names a different record"
            elif iat > int(current.timestamp()) or exp < int(current.timestamp()):
                binding_detail = "presentation is outside its time window"
            elif binding["sdh"] != digest_of_disclosures(disclosures):
                binding_detail = "disclosure digest hash does not match the disclosures"
            else:
                cnf = payload.get("cnf")
                if isinstance(cnf, dict):
                    binding_ok = verify_es256(
                        public_key_from_jwk(cnf),
                        binding_message(
                            binding["aud"],
                            binding["nonce"],
                            iat,
                            exp,
                            str(binding["record_id"]),
                            binding["sdh"],
                        ),
                        binding["sig"],
                    )
                if not binding_ok:
                    binding_detail = "holder signature does not match this binding"
        except (ValueError, TypeError, KeyError):
            binding_ok = False
    steps.append(
        VerifyStep(
            name="holder_binding",
            ok=binding_ok,
            detail=(
                f"created by the holder for {audience!r}, inside its time window"
                if binding_ok
                else binding_detail
            ),
        )
    )

    valid = all(step.ok for step in steps)
    note = (
        "This proves the record is intact, who issued it, and that the holder chose "
        "this audience and expiry. It does not prove skill or authorship."
        if valid
        else "At least one check failed; do not trust this presentation."
    )
    return VerifyReport(
        valid=valid,
        steps=steps,
        record_id=record_id,
        audience=str(audience) if audience is not None else None,
        revealed=revealed,
        hidden_digest_count=hidden_digest_count,
        note=note,
    )


__all__ = ["VerifyReport", "VerifyStep", "verify_presentation"]
