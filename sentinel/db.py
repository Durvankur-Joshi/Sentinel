"""Database engine, session and audit-log helpers (SQLite + SQLAlchemy 2.x)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from sentinel.config import Settings, get_settings
from sentinel.models import AuditLog, Base


def utc_now_iso(moment: datetime | None = None) -> str:
    """Format a timezone-aware datetime as ISO-8601 UTC with a trailing Z."""
    current = moment if moment is not None else datetime.now(UTC)
    if current.tzinfo is None:
        raise ValueError("datetime must be timezone-aware")
    return current.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def sqlite_url(db: str | Path) -> str:
    """Accept either a SQLAlchemy URL or a filesystem path."""
    text = str(db)
    if text.startswith("sqlite"):
        return text
    if text == ":memory:":
        return "sqlite+pysqlite:///:memory:"
    return f"sqlite:///{Path(text).as_posix()}"


def create_db_engine(db: str | Path) -> Engine:
    """Create a SQLite engine, making parent directories and enabling foreign keys."""
    text = str(db)
    if not text.startswith("sqlite") and text != ":memory:":
        Path(text).parent.mkdir(parents=True, exist_ok=True)
    # check_same_thread=False lets FastAPI run a sync dependency and its endpoint
    # (possibly in different threadpool threads) on one SQLite connection.
    engine = create_engine(
        sqlite_url(db), future=True, connect_args={"check_same_thread": False}
    )

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return engine


def init_db(engine: Engine) -> None:
    """Create all tables if they do not exist."""
    Base.metadata.create_all(engine)


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Session factory bound to `engine`."""
    return sessionmaker(bind=engine, expire_on_commit=False)


def open_database(settings: Settings | None = None) -> tuple[Engine, sessionmaker[Session]]:
    """Open the configured database, creating tables on first use."""
    active = settings or get_settings()
    engine = create_db_engine(active.db_path)
    init_db(engine)
    return engine, make_session_factory(engine)


@contextmanager
def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    """Transactional scope: commit on success, roll back on any exception."""
    session = factory()
    try:
        yield session
        session.commit()
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()


def write_audit(
    session: Session,
    *,
    actor: str,
    action: str,
    ref: str | None = None,
    detail: dict[str, Any] | None = None,
    ts: str | None = None,
) -> AuditLog:
    """Append one audit_log row (committed with the caller's transaction)."""
    entry = AuditLog(
        ts=ts or utc_now_iso(),
        actor=actor,
        action=action,
        ref=ref,
        detail=detail,
    )
    session.add(entry)
    return entry
