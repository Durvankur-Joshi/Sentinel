"""Shared pytest fixtures: synthetic keys, mock signer and a fresh SQLite DB per test."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from sentinel.config import RINGS_SIM_KEY_FILE, get_settings
from sentinel.db import create_db_engine, init_db, make_session_factory, session_scope
from sentinel.generator.mock_signer import MockRingsSigner
from sentinel.generator.personas import generate_batch
from sentinel.keys import init_keys


@pytest.fixture(autouse=True)
def offline_gemini(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force a blank Gemini key in every test.

    pydantic-settings gives real environment variables precedence over `.env`
    files, so setting `GEMINI_API_KEY=""` hides a developer's real key (which
    D6 evaluation needs) from every `Settings(...)` construction. The cache
    clear is required because importing `sentinel.app` (its module-level
    `app = create_app()`) calls `get_settings()` at collection time and would
    otherwise pin the real key for the whole test session. Tests must never
    call the real model: they inject fake clients or take the deterministic
    fallback.
    """
    monkeypatch.setenv("GEMINI_API_KEY", "")
    get_settings.cache_clear()


@pytest.fixture(scope="session")
def keys_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Throwaway key directory for the test session (never the repo's keys/)."""
    directory = tmp_path_factory.mktemp("keys")
    init_keys(directory)
    return directory


@pytest.fixture(scope="session")
def signer(keys_dir: Path) -> MockRingsSigner:
    """Mock Rings signer loaded from the throwaway key directory."""
    return MockRingsSigner.from_key_file(keys_dir / RINGS_SIM_KEY_FILE)


@pytest.fixture(scope="session")
def genuine_batch(signer: MockRingsSigner) -> dict[str, Any]:
    """One genuine batch shared by read-only tamper tests (tests deep-copy it)."""
    return generate_batch("genuine", 7, signer)


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    db_engine = create_db_engine(tmp_path / "sentinel_test.db")
    init_db(db_engine)
    try:
        yield db_engine
    finally:
        db_engine.dispose()


@pytest.fixture
def session_factory(engine: Engine) -> sessionmaker[Session]:
    return make_session_factory(engine)


@pytest.fixture
def session(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_scope(session_factory) as db_session:
        yield db_session
