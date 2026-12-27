"""SQLAlchemy 2.x models for the SQLite database (spec section 7.3).

Timestamps are ISO-8601 UTC strings ("YYYY-MM-DDTHH:MM:SSZ") stored as TEXT
[ASSUMPTION] so the database, signed payloads and API all use one format.
JSON columns hold structured data exactly as the spec lists them.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import JSON, Boolean, ForeignKey, Integer, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Declarative base for all Sentinel tables."""


class User(Base):
    """A worker (holder) profile. Synthetic data only."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    college: Mapped[str | None] = mapped_column(Text, nullable=True)
    holder_jwk: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)


class LogBatch(Base):
    """An ingested log batch and whether it passed the four integrity checks."""

    __tablename__ = "log_batches"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    chain_tip: Mapped[str] = mapped_column(Text, nullable=False)
    signer_kid: Mapped[str] = mapped_column(Text, nullable=False)
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    raw: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class Event(Base):
    """A single verified log event; `features` is filled by D2 feature extraction."""

    __tablename__ = "events"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    batch_id: Mapped[str] = mapped_column(ForeignKey("log_batches.id"), nullable=False)
    session_id: Mapped[str] = mapped_column(Text, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    type: Mapped[str] = mapped_column(Text, nullable=False)
    started_at: Mapped[str] = mapped_column(Text, nullable=False)
    ended_at: Mapped[str] = mapped_column(Text, nullable=False)
    features: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    artifact_sha: Mapped[str | None] = mapped_column(Text, nullable=True)
    artifact_text: Mapped[str | None] = mapped_column(Text, nullable=True)


class Consent(Base):
    """What a worker allowed the evidence pipeline to read, why, and until when."""

    __tablename__ = "consents"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    session_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[str] = mapped_column(Text, nullable=False)
    revoked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class Validation(Base):
    """One validation run for a consent: status and score computed by code."""

    __tablename__ = "validations"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    consent_id: Mapped[str] = mapped_column(ForeignKey("consents.id"), nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    score_bp: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rules_version: Mapped[str] = mapped_column(Text, nullable=False)
    llm_used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)


class Finding(Base):
    """A rule or LLM finding attached to a validation."""

    __tablename__ = "findings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    validation_id: Mapped[str] = mapped_column(
        ForeignKey("validations.id"), nullable=False
    )
    rule_id: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(Text, nullable=False)
    weight_bp: Mapped[int] = mapped_column(Integer, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_refs: Mapped[list[str]] = mapped_column(JSON, nullable=False)


class ReviewItem(Base):
    """Human-review queue entry for a validation that needs a person."""

    __tablename__ = "review_items"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    validation_id: Mapped[str] = mapped_column(
        ForeignKey("validations.id"), nullable=False
    )
    state: Mapped[str] = mapped_column(Text, nullable=False)
    reviewer: Mapped[str | None] = mapped_column(Text, nullable=True)
    decision: Mapped[str | None] = mapped_column(Text, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[str | None] = mapped_column(Text, nullable=True)


class Record(Base):
    """A signed skill record plus its anchor bookkeeping.

    `salts_json` belongs to the worker's wallet; in the prototype the backend
    plays the wallet (stated openly in the README).
    """

    __tablename__ = "records"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    validation_id: Mapped[str] = mapped_column(
        ForeignKey("validations.id"), nullable=False
    )
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    signature: Mapped[str] = mapped_column(Text, nullable=False)
    salts_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    issued_at: Mapped[str] = mapped_column(Text, nullable=False)
    record_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    anchor_tx: Mapped[str | None] = mapped_column(Text, nullable=True)
    anchor_chain_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    anchor_block: Mapped[int | None] = mapped_column(Integer, nullable=True)
    anchored_at: Mapped[str | None] = mapped_column(Text, nullable=True)


class Presentation(Base):
    """A holder-bound, audience-specific presentation of a record."""

    __tablename__ = "presentations"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    record_id: Mapped[str] = mapped_column(ForeignKey("records.id"), nullable=False)
    audience: Mapped[str] = mapped_column(Text, nullable=False)
    nonce: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)


class Revocation(Base):
    """Off-chain revocation list entry, with optional on-chain revoke tx."""

    __tablename__ = "revocations"

    record_id: Mapped[str] = mapped_column(
        ForeignKey("records.id"), primary_key=True
    )
    revoked_at: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    revoke_tx: Mapped[str | None] = mapped_column(Text, nullable=True)


class AuditLog(Base):
    """Append-only trail of every orchestrator transition and decision."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[str] = mapped_column(Text, nullable=False)
    actor: Mapped[str] = mapped_column(Text, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    detail: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
