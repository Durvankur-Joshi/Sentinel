"""Demo seeding so the review console is never empty (improvement spec section 4).

`seed_demo` creates one deterministic scenario per demo user:

- genuine (fixed seed): a verified validation and its signed record;
- padded (fixed seed): a validation waiting in the review queue;
- scripted_fake (fixed seed): a flagged validation;
- unverifiable: a tampered batch rejected at ingest.

The function is idempotent: running it twice reuses the batches, consents,
validations, review item and record instead of creating duplicates. Seeding
uses the deterministic paths (no LLM calls) so the outcomes are reproducible;
only the record/validation ids differ between fresh databases.

CLI: `python -m sentinel.demo seed`
"""

from __future__ import annotations

import argparse
import copy
import sys
from datetime import datetime
from typing import Any

from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import select
from sqlalchemy.orm import Session

from sentinel.config import Settings, get_settings
from sentinel.consent import create_consent
from sentinel.db import open_database, session_scope
from sentinel.features import session_summaries_for_user
from sentinel.generator.mock_signer import MockRingsSigner
from sentinel.generator.personas import batch_id_for, generate_batch
from sentinel.ingest import ingest_batch, verify_batch_integrity
from sentinel.issuer import build_record
from sentinel.keys import load_private_key
from sentinel.models import Consent, Record, ReviewItem, Validation
from sentinel.models import LogBatch as LogBatchRow
from sentinel.validation import run_validation

# Scenario catalogue for `GET /api/demo/personas` and the worker app step 1.
PERSONA_SCENARIOS: tuple[dict[str, str], ...] = (
    {
        "id": "genuine",
        "title": "Genuine worker",
        "description": (
            "Realistic work sessions with varied tasks and timing — should verify "
            "and become a signed record."
        ),
    },
    {
        "id": "padded",
        "title": "Padded profile",
        "description": (
            "Inflated volume with mostly easy tasks, long idle stretches and "
            "near-duplicate notes — should go to a human reviewer."
        ),
    },
    {
        "id": "scripted_fake",
        "title": "Scripted fake",
        "description": (
            "Machine-timed bursts with impossible task durations — should be flagged."
        ),
    },
    {
        "id": "genuine_fast_expert",
        "title": "Fast expert",
        "description": (
            "A fast but genuine expert working just above the minimum task "
            "durations — checks the rules do not punish speed."
        ),
    },
    {
        "id": "genuine_night_owl",
        "title": "Night owl",
        "description": (
            "A genuine worker who works late; some seeds include one long cram "
            "session that is sent to review."
        ),
    },
    {
        "id": "careful_faker",
        "title": "Careful faker",
        "description": (
            "A patient faker with human-like timing and original notes — the "
            "rules alone often miss it; the evaluation reports that openly."
        ),
    },
)

# Fixed seeds for reproducible demo cases. Seed 7 genuine verifies; seed 0
# padded reaches needs_review (R4 + R6); seed 0 scripted_fake is flagged.
DEMO_SEEDS: dict[str, int] = {
    "genuine": 7,
    "padded": 0,
    "scripted_fake": 0,
}
DEMO_UNVERIFIABLE_SEED = 4242
DEMO_CONSENT_PURPOSE = "Sentinel demo scenario seeding"
DEMO_CONSENT_TTL_DAYS = 30
UNVERIFIABLE_USER_ID = "u_demo_unverifiable"


def persona_catalog() -> list[dict[str, str]]:
    """Scenario cards for the worker app: id, title and one-sentence description."""
    return [dict(item) for item in PERSONA_SCENARIOS]


def _has_batch(db: Session, persona: str, seed: int) -> bool:
    return db.get(LogBatchRow, batch_id_for(persona, seed)) is not None


def _ensure_ingested(
    db: Session,
    *,
    persona: str,
    seed: int,
    signer: MockRingsSigner,
    now: datetime | None,
) -> tuple[str, bool]:
    """Ingest one fixed batch if it is not stored yet; return (batch_id, created)."""
    batch_id = batch_id_for(persona, seed)
    if db.get(LogBatchRow, batch_id) is not None:
        return batch_id, False
    batch = generate_batch(persona, seed, signer)
    ingest_batch(db, batch, signer.public_key, now=now)
    db.flush()
    return batch_id, True


def _ensure_validation(
    db: Session,
    *,
    user_id: str,
    session_ids: list[str],
    settings: Settings,
    now: datetime | None,
    counters: dict[str, int],
) -> Validation:
    """Reuse the latest seeded validation for this user, or create consent + run it."""
    existing = db.scalars(
        select(Validation)
        .join(Consent, Validation.consent_id == Consent.id)
        .where(Consent.user_id == user_id, Consent.purpose == DEMO_CONSENT_PURPOSE)
        .order_by(Validation.created_at.desc(), Validation.id.desc())
    ).first()
    if existing is not None:
        return existing
    consent = create_consent(
        db,
        user_id=user_id,
        session_ids=session_ids,
        purpose=DEMO_CONSENT_PURPOSE,
        ttl_days=DEMO_CONSENT_TTL_DAYS,
        now=now,
    )
    counters["consents"] += 1
    validation = run_validation(
        db,
        consent.id,
        rules_version=settings.rules_version,
        now=now,
        settings=settings,
    )
    counters["validations"] += 1
    db.flush()
    return validation


def _ensure_tampered_batch(
    db: Session,
    *,
    signer: MockRingsSigner,
    now: datetime | None,
) -> tuple[dict[str, Any], bool]:
    """Store one tampered batch with a broken signature (unverifiable, no events)."""
    batch_id = batch_id_for("genuine", DEMO_UNVERIFIABLE_SEED)
    existing = db.get(LogBatchRow, batch_id)
    if existing is not None:
        return {
            "scenario": "unverifiable",
            "title": "Tampered batch",
            "user_id": existing.user_id,
            "batch_id": existing.id,
            "status": "unverifiable",
            "failed_checks": [
                check.name
                for check in verify_batch_integrity(existing.raw, signer.public_key)
                if not check.ok
            ],
        }, False
    batch = copy.deepcopy(generate_batch("genuine", DEMO_UNVERIFIABLE_SEED, signer))
    batch["user_ref"] = UNVERIFIABLE_USER_ID
    signature = batch["signature"]
    batch["signature"] = signature[:-4] + ("AAAA" if signature[-4:] != "AAAA" else "BBBB")
    result = ingest_batch(db, batch, signer.public_key, now=now)
    db.flush()
    return {
        "scenario": "unverifiable",
        "title": "Tampered batch",
        "user_id": UNVERIFIABLE_USER_ID,
        "batch_id": result.batch_id,
        "status": result.status,
        "failed_checks": [check.name for check in result.checks if not check.ok],
    }, True


def seed_demo(
    db: Session,
    *,
    settings: Settings,
    signer: MockRingsSigner,
    issuer_key: ec.EllipticCurvePrivateKey,
    holder_key: ec.EllipticCurvePrivateKey,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Seed the four demo scenarios idempotently. Caller owns the transaction."""
    # Seeding stays deterministic and fast: no LLM calls for checks or summaries.
    seed_settings = settings.model_copy(update={"gemini_api_key": ""})
    counters: dict[str, int] = {"ingested": 0, "consents": 0, "validations": 0, "records": 0}
    scenarios: list[dict[str, Any]] = []

    for persona in ("genuine", "padded", "scripted_fake"):
        seed = DEMO_SEEDS[persona]
        batch_id, created = _ensure_ingested(
            db, persona=persona, seed=seed, signer=signer, now=now
        )
        if created:
            counters["ingested"] += 1
        user_id = f"u_demo_{persona}"
        sessions = [
            summary.session_id for summary in session_summaries_for_user(db, user_id)
        ]
        validation = _ensure_validation(
            db,
            user_id=user_id,
            session_ids=sessions,
            settings=seed_settings,
            now=now,
            counters=counters,
        )
        review_item = db.scalars(
            select(ReviewItem).where(ReviewItem.validation_id == validation.id)
        ).first()
        item: dict[str, Any] = {
            "scenario": persona,
            "title": next(
                entry["title"] for entry in PERSONA_SCENARIOS if entry["id"] == persona
            ),
            "user_id": user_id,
            "batch_id": batch_id,
            "consent_id": validation.consent_id,
            "validation_id": validation.id,
            "status": validation.status,
            "review_item_id": review_item.id if review_item is not None else None,
            "record_id": None,
            "record_hash": None,
        }
        if persona == "genuine" and validation.status == "verified":
            record = db.scalars(
                select(Record).where(Record.validation_id == validation.id).limit(1)
            ).first()
            if record is None:
                record = build_record(
                    db,
                    validation_id=validation.id,
                    issuer_key=issuer_key,
                    holder_key=holder_key,
                    settings=seed_settings,
                    now=now,
                )
                counters["records"] += 1
                db.flush()
            item["record_id"] = record.id
            item["record_hash"] = record.record_hash
        scenarios.append(item)

    tampered, tampered_created = _ensure_tampered_batch(db, signer=signer, now=now)
    if tampered_created:
        counters["ingested"] += 1
    scenarios.append(tampered)
    return {
        "demo_mode": True,
        "created": counters,
        "scenarios": scenarios,
    }


def _load_cli_keys(
    settings: Settings,
) -> tuple[MockRingsSigner, ec.EllipticCurvePrivateKey, ec.EllipticCurvePrivateKey]:
    if not settings.rings_sim_key_path.exists():
        raise FileNotFoundError(
            "missing keys; run `python -m sentinel.keys init` first "
            f"(looked in {settings.keys_dir})"
        )
    signer = MockRingsSigner.from_key_file(settings.rings_sim_key_path)
    issuer_key = load_private_key(settings.issuer_key_path)
    holder_key = load_private_key(settings.holder_key_path)
    return signer, issuer_key, holder_key


def _print_seed(result: dict[str, Any]) -> None:
    for item in result["scenarios"]:
        extra = ""
        if item.get("record_id"):
            extra = f" record={item['record_id']}"
        if item.get("review_item_id"):
            extra = f" review_item={item['review_item_id']}"
        if item.get("failed_checks"):
            extra = f" failed_checks={','.join(item['failed_checks'])}"
        print(
            f"  {item['scenario']}: status={item['status']} "
            f"user={item['user_id']} batch={item['batch_id']}{extra}"
        )
    created = result["created"]
    print(
        "seeded demo scenarios: "
        f"ingested={created['ingested']} consents={created['consents']} "
        f"validations={created['validations']} records={created['records']}"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m sentinel.demo",
        description="Sentinel demo helpers (improvement spec section 4).",
    )
    parser.add_argument("command", choices=["seed"])
    args = parser.parse_args(argv)
    if args.command != "seed":  # pragma: no cover - argparse enforces choices
        return 2

    settings = get_settings()
    try:
        signer, issuer_key, holder_key = _load_cli_keys(settings)
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    _engine, factory = open_database(settings)
    with session_scope(factory) as db:
        result = seed_demo(
            db,
            settings=settings,
            signer=signer,
            issuer_key=issuer_key,
            holder_key=holder_key,
        )
    _print_seed(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
