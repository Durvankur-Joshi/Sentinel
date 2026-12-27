"""Database model tests: every table and column from spec section 7.3 exists."""

from __future__ import annotations

from sqlalchemy import Engine, inspect, select
from sqlalchemy.orm import Session

from sentinel.db import utc_now_iso, write_audit
from sentinel.models import (
    AuditLog,
    Consent,
    Event,
    Finding,
    LogBatch,
    Presentation,
    Record,
    ReviewItem,
    Revocation,
    User,
    Validation,
)

EXPECTED_COLUMNS: dict[str, set[str]] = {
    "users": {"id", "display_name", "college", "holder_jwk"},
    "log_batches": {"id", "user_id", "chain_tip", "signer_kid", "verified", "raw"},
    "events": {
        "id",
        "batch_id",
        "session_id",
        "seq",
        "type",
        "started_at",
        "ended_at",
        "features",
        "artifact_sha",
        "artifact_text",
    },
    "consents": {
        "id",
        "user_id",
        "session_ids",
        "purpose",
        "created_at",
        "expires_at",
        "revoked",
    },
    "validations": {
        "id",
        "consent_id",
        "status",
        "score_bp",
        "rules_version",
        "llm_used",
        "result",
        "created_at",
    },
    "findings": {
        "id",
        "validation_id",
        "rule_id",
        "severity",
        "weight_bp",
        "explanation",
        "evidence_refs",
    },
    "review_items": {
        "id",
        "validation_id",
        "state",
        "reviewer",
        "decision",
        "note",
        "decided_at",
    },
    "records": {
        "id",
        "validation_id",
        "payload",
        "signature",
        "salts_json",
        "status",
        "issued_at",
        "record_hash",
        "anchor_tx",
        "anchor_chain_id",
        "anchor_block",
        "anchored_at",
    },
    "presentations": {
        "id",
        "record_id",
        "audience",
        "nonce",
        "expires_at",
        "body",
        "created_at",
    },
    "revocations": {"record_id", "revoked_at", "reason", "revoke_tx"},
    "audit_log": {"id", "ts", "actor", "action", "ref", "detail"},
}


def test_all_tables_and_columns_match_spec(engine: Engine) -> None:
    inspector = inspect(engine)
    assert set(inspector.get_table_names()) == set(EXPECTED_COLUMNS)
    for table, expected in EXPECTED_COLUMNS.items():
        actual = {column["name"] for column in inspector.get_columns(table)}
        assert actual == expected, table


def test_primary_keys_and_autoincrement_ids(engine: Engine) -> None:
    inspector = inspect(engine)
    assert inspector.get_pk_constraint("users")["constrained_columns"] == ["id"]
    assert inspector.get_pk_constraint("revocations")["constrained_columns"] == ["record_id"]
    assert inspector.get_pk_constraint("audit_log")["constrained_columns"] == ["id"]
    audit_cols = {column["name"]: column for column in inspector.get_columns("audit_log")}
    assert str(audit_cols["id"]["type"]).upper() == "INTEGER"
    finding_cols = {column["name"]: column for column in inspector.get_columns("findings")}
    assert str(finding_cols["id"]["type"]).upper() == "INTEGER"
    # Integer primary keys autoincrement on SQLite; the roundtrip test inserts
    # findings and audit rows without ids and gets increasing ids back.


def test_roundtrip_across_all_tables(session: Session) -> None:
    session.add(
        User(
            id="u_demo_genuine",
            display_name="Meera Synthetic",
            college="Synthetic Institute of Technology, Pune",
            holder_jwk={"kty": "EC", "crv": "P-256", "x": "x", "y": "y"},
        )
    )
    session.flush()
    session.add(
        LogBatch(
            id="b_1",
            user_id="u_demo_genuine",
            chain_tip="tip",
            signer_kid="rings-sim-1",
            verified=True,
            raw={"batch_id": "b_1"},
        )
    )
    session.flush()
    session.add(
        Event(
            id="e_000001",
            batch_id="b_1",
            session_id="s_01",
            seq=1,
            type="session_start",
            started_at="2026-11-01T10:00:00Z",
            ended_at="2026-11-01T10:00:00Z",
            features=None,
            artifact_sha=None,
            artifact_text=None,
        )
    )
    session.add(
        Consent(
            id="c_1",
            user_id="u_demo_genuine",
            session_ids=["s_01"],
            purpose="demo skill record",
            created_at="2026-12-01T10:00:00Z",
            expires_at="2027-01-01T10:00:00Z",
            revoked=False,
        )
    )
    session.flush()
    session.add(
        Validation(
            id="v_1",
            consent_id="c_1",
            status="needs_review",
            score_bp=7500,
            rules_version="2026.12-a",
            llm_used=False,
            result={"findings": 1},
            created_at="2026-12-01T10:01:00Z",
        )
    )
    session.flush()
    session.add(
        Finding(
            validation_id="v_1",
            rule_id="R4",
            severity="medium",
            weight_bp=2000,
            explanation="Idle share over 60%.",
            evidence_refs=["e_000001"],
        )
    )
    session.add(
        ReviewItem(
            id="ri_1",
            validation_id="v_1",
            state="pending",
            reviewer=None,
            decision=None,
            note=None,
            decided_at=None,
        )
    )
    session.add(
        Record(
            id="r_1",
            validation_id="v_1",
            payload={"schema": "sentinel/1"},
            signature="sig",
            salts_json={"name": "salt"},
            status="issued",
            issued_at="2026-12-01T10:05:00Z",
            record_hash=None,
            anchor_tx=None,
            anchor_chain_id=None,
            anchor_block=None,
            anchored_at=None,
        )
    )
    session.flush()
    session.add(
        Presentation(
            id="p_1",
            record_id="r_1",
            audience="employer:acme-demo",
            nonce="nonce",
            expires_at="2026-12-08T10:05:00Z",
            body={"record": {}, "disclosures": []},
            created_at="2026-12-01T10:06:00Z",
        )
    )
    session.add(
        Revocation(
            record_id="r_1",
            revoked_at="2026-12-02T10:00:00Z",
            reason="issued in error",
            revoke_tx=None,
        )
    )
    write_audit(session, actor="test", action="test.action", ref="b_1", detail={"ok": True})
    write_audit(session, actor="test", action="test.second")
    session.flush()

    event = session.get(Event, "e_000001")
    assert event is not None and event.batch_id == "b_1"
    record = session.get(Record, "r_1")
    assert record is not None and record.salts_json == {"name": "salt"}
    logs = session.scalars(select(AuditLog).order_by(AuditLog.id)).all()
    assert [entry.action for entry in logs] == ["test.action", "test.second"]
    assert logs[0].detail == {"ok": True}
    assert logs[0].id < logs[1].id
    assert logs[0].ts.endswith("Z")


def test_utc_now_iso_format() -> None:
    assert utc_now_iso().endswith("Z")
    assert len(utc_now_iso()) == 20
