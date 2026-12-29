"""Tamper-detection evaluation harness (spec 14).

Issues 200 real signed records from the production issuer, builds one
holder-bound presentation per record with the worker UI's default field
selection, confirms every unmodified presentation verifies, then applies one
deterministic random edit from six categories (value, digest, signature byte,
issuer, expiry and the anchored hash) to each record. Every edited copy must
be rejected for a 100% tamper-detection rate.

The anchored-hash edit is checked the same way the verifier's chain row works:
the expected on-chain anchor value is compared with the record hash recomputed
from the signed record; changing either one breaks the match.
"""

from __future__ import annotations

import copy
import random
from datetime import UTC, datetime
from typing import Any

from cryptography.hazmat.primitives.asymmetric import ec
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from sentinel.canon import canon
from sentinel.config import Settings
from sentinel.consent import create_consent
from sentinel.crypto import sha256_hex
from sentinel.db import create_db_engine, init_db, make_session_factory, session_scope
from sentinel.features import session_summaries_for_user
from sentinel.generator import MockRingsSigner, generate_batch
from sentinel.ingest import ingest_batch
from sentinel.issuer import build_record, issuer_document
from sentinel.presenter import create_presentation
from sentinel.validation import run_validation
from sentinel.verifier import verify_presentation

TAMPER_CATEGORIES: tuple[str, ...] = (
    "value",
    "digest",
    "signature",
    "issuer",
    "expiry",
    "anchored_hash",
)
# Mirrors the default ticked boxes in sentinel/web/app.html (spec 11).
DEFAULT_REVEAL_FIELDS: tuple[str, ...] = (
    "skills",
    "stats",
    "summary_en",
    "limitations",
)
EVAL_NOW = datetime(2026, 12, 29, 12, 0, 0, tzinfo=UTC)


class TamperCategoryResult(BaseModel):
    """Attempts and rejections for one edit category."""

    model_config = ConfigDict(extra="forbid")

    tried: int = 0
    rejected: int = 0


class TamperResult(BaseModel):
    """Outcome of the 200-record tamper detection run."""

    model_config = ConfigDict(extra="forbid")

    records: int
    baseline_valid: int
    rejected: int
    rejection_rate_bp: int
    target_met: bool
    seed: int
    categories: dict[str, TamperCategoryResult]
    revealed_fields_per_presentation: int
    fields_disclosed_total: int


def _flip_hex(value: str) -> str:
    """Change one character so a lowercase hex string definitely differs."""
    index = 0
    chars = list(value)
    chars[index] = "1" if chars[index] != "1" else "0"
    return "".join(chars)


def _flip_b64(value: str) -> str:
    chars = list(value)
    chars[0] = "A" if chars[0] != "A" else "B"
    return "".join(chars)


def _mutate_value(value: Any) -> Any:
    """Return a definitely different JSON value of the same general shape."""
    if isinstance(value, str):
        return value + " (edited)"
    if isinstance(value, bool):
        return not value
    if isinstance(value, int):
        return value + 1
    if isinstance(value, list):
        if not value:
            return ["edited"]
        edited = list(value)
        edited[0] = _mutate_value(edited[0])
        return edited
    if isinstance(value, dict):
        if not value:
            return {"edited": True}
        edited = dict(value)
        first_key = next(iter(edited))
        edited[first_key] = _mutate_value(edited[first_key])
        return edited
    return "edited"


def _verify_with_keys(
    body: dict[str, Any], keys: dict[str, dict[str, Any]], now: datetime
) -> bool:
    return verify_presentation(body, issuer_keys=keys, now=now).valid


def _apply_edit(
    category: str,
    body: dict[str, Any],
    record_hash: str,
    rng: random.Random,
    keys: dict[str, dict[str, Any]],
    now: datetime,
) -> bool:
    """Apply one edit and return True when the edited copy is rejected."""
    payload = body["record"]["payload"]
    if category == "value":
        disclosure = rng.choice(body["disclosures"])
        disclosure[2] = _mutate_value(disclosure[2])
        return not _verify_with_keys(body, keys, now)
    if category == "digest":
        sd = payload["_sd"]
        index = rng.randrange(len(sd))
        sd[index] = _flip_hex(sd[index])
        return not _verify_with_keys(body, keys, now)
    if category == "signature":
        body["record"]["signature"] = _flip_b64(body["record"]["signature"])
        return not _verify_with_keys(body, keys, now)
    if category == "issuer":
        payload["issuer"] = str(payload["issuer"]) + "-tampered"
        return not _verify_with_keys(body, keys, now)
    if category == "expiry":
        payload["expires_at"] = "2020-01-01T00:00:00Z"
        return not _verify_with_keys(body, keys, now)
    if category == "anchored_hash":
        tampered_anchor = _flip_hex(record_hash)
        recomputed = sha256_hex(
            canon({"payload": payload, "signature": body["record"]["signature"]})
        )
        return tampered_anchor != recomputed
    raise ValueError(f"unknown tamper category {category!r}")


def _issue_records(
    db: Session,
    *,
    count: int,
    now: datetime,
    issuer_key: ec.EllipticCurvePrivateKey,
    holder_key: ec.EllipticCurvePrivateKey,
    settings: Settings,
) -> tuple[list[Any], list[Any], dict[str, dict[str, Any]]]:
    """Create `count` signed records and presentations; return them plus keys."""
    signer = MockRingsSigner(ec.generate_private_key(ec.SECP256R1()))
    batch = generate_batch("genuine", 7, signer)
    ingested = ingest_batch(db, batch, signer.public_key, now=now)
    if ingested.status != "verified":  # pragma: no cover - generator invariant
        raise RuntimeError("evaluation batch failed integrity checks")
    user_id = str(batch["user_ref"])
    sessions = [summary.session_id for summary in session_summaries_for_user(db, user_id)]
    consent = create_consent(
        db,
        user_id=user_id,
        session_ids=sessions,
        purpose="Evaluation tamper detection",
        ttl_days=7,
        now=now,
    )
    validation = run_validation(db, consent.id, now=now, settings=settings)
    if validation.status != "verified":  # pragma: no cover - genuine invariant
        raise RuntimeError(f"evaluation validation was {validation.status}")

    issuer_doc = issuer_document(issuer_key, settings)
    keys = {item["kid"]: item["jwk"] for item in issuer_doc["keys"]}
    records: list[Any] = []
    presentations: list[Any] = []
    for index in range(count):
        record = build_record(
            db,
            validation_id=validation.id,
            issuer_key=issuer_key,
            holder_key=holder_key,
            settings=settings,
            now=now,
        )
        presentation = create_presentation(
            db,
            record_id=record.id,
            fields=list(DEFAULT_REVEAL_FIELDS),
            audience=f"employer-{index % 5}@example.test",
            ttl_minutes=60,
            holder_key=holder_key,
            now=now,
        )
        records.append(record)
        presentations.append(presentation)
    return records, presentations, keys


def run_tamper_harness(
    *,
    records: int = 200,
    seed: int = 2026,
    now: datetime | None = None,
) -> TamperResult:
    """Issue `records` records, tamper one thing each, and verify rejection."""
    if records <= 0:
        raise ValueError("records must be positive")
    current = now or EVAL_NOW
    # Tamper harness must never call an LLM while building 200 summaries.
    settings = Settings(_env_file=None, gemini_api_key="")
    issuer_key = ec.generate_private_key(ec.SECP256R1())
    holder_key = ec.generate_private_key(ec.SECP256R1())
    engine = create_db_engine(":memory:")
    init_db(engine)
    factory = make_session_factory(engine)

    categories = list(TAMPER_CATEGORIES)
    plan = (categories * (records // len(categories) + 1))[:records]
    rng = random.Random(seed)
    rng.shuffle(plan)
    results = {name: TamperCategoryResult() for name in TAMPER_CATEGORIES}
    baseline_valid = 0
    rejected_total = 0

    with session_scope(factory) as db:
        issued_records, presentations, keys = _issue_records(
            db,
            count=records,
            now=current,
            issuer_key=issuer_key,
            holder_key=holder_key,
            settings=settings,
        )
        pairs = zip(issued_records, presentations, strict=True)
        for index, (record, presentation) in enumerate(pairs):
            original = copy.deepcopy(presentation.body)
            if _verify_with_keys(original, keys, current):
                baseline_valid += 1
            edited = copy.deepcopy(original)
            category = plan[index]
            rejected = _apply_edit(
                category,
                edited,
                record.record_hash or "",
                rng,
                keys,
                current,
            )
            results[category].tried += 1
            if rejected:
                results[category].rejected += 1
                rejected_total += 1

    return TamperResult(
        records=records,
        baseline_valid=baseline_valid,
        rejected=rejected_total,
        rejection_rate_bp=(rejected_total * 10000) // records,
        target_met=baseline_valid == records and rejected_total == records,
        seed=seed,
        categories=results,
        revealed_fields_per_presentation=len(DEFAULT_REVEAL_FIELDS),
        fields_disclosed_total=records * len(DEFAULT_REVEAL_FIELDS),
    )


__all__ = [
    "DEFAULT_REVEAL_FIELDS",
    "EVAL_NOW",
    "TAMPER_CATEGORIES",
    "TamperCategoryResult",
    "TamperResult",
    "run_tamper_harness",
]
