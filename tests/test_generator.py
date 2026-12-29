"""Generator tests: deterministic per seed, persona shapes, valid chains and signatures."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from sentinel.canon import canon
from sentinel.constants import DIFFICULTY_MIN_SECONDS, GENESIS_PREV_HASH, RINGS_SIM_KID
from sentinel.crypto import b64u, sha256, verify_es256
from sentinel.generator import PERSONAS, MockRingsSigner, generate_batch
from sentinel.generator.personas import chain_tip_of
from sentinel.ingest import verify_batch_integrity
from sentinel.schemas import LogBatch
from sentinel.sources import LogSource, RingsSource, SyntheticSource, synthetic_profile
from sentinel.sources.synthetic import _PROFILES

TS_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def _parse(text: str) -> datetime:
    return datetime.strptime(text, TS_FORMAT).replace(tzinfo=UTC)


def _duration_seconds(event: dict[str, Any]) -> int:
    return int((_parse(event["ended_at"]) - _parse(event["started_at"])).total_seconds())


def _tasks(batch: dict[str, Any]) -> list[dict[str, Any]]:
    return [event for event in batch["events"] if event["artifact"] is not None]


def _jaccard(left: str, right: str) -> float:
    def shingles(text: str) -> set[tuple[str, ...]]:
        words = text.split()
        return {tuple(words[i : i + 5]) for i in range(len(words) - 4)}

    a, b = shingles(left), shingles(right)
    return len(a & b) / len(a | b)


def _unsigned(batch: dict[str, Any]) -> dict[str, Any]:
    """Batch content without the signature (ECDSA uses a fresh random nonce per call)."""
    return {key: value for key, value in batch.items() if key != "signature"}


def test_deterministic_per_persona_and_seed(signer: MockRingsSigner) -> None:
    for persona in PERSONAS:
        first = generate_batch(persona, 7, signer)
        second = generate_batch(persona, 7, signer)
        other = generate_batch(persona, 8, signer)
        assert canon(_unsigned(first)) == canon(_unsigned(second))
        assert first["signature"] != "" and second["signature"] != ""
        assert first["batch_id"] != other["batch_id"]
        assert _unsigned(first) != _unsigned(other)


def test_personas_produce_distinct_batches(signer: MockRingsSigner) -> None:
    batches = {persona: generate_batch(persona, 3, signer) for persona in PERSONAS}
    assert len({batch["batch_id"] for batch in batches.values()}) == len(PERSONAS)
    assert {batch["user_ref"] for batch in batches.values()} == {
        f"u_demo_{persona}" for persona in PERSONAS
    }


def test_batch_schema_chain_tip_and_signature(signer: MockRingsSigner) -> None:
    batch = generate_batch("genuine", 0, signer)
    parsed = LogBatch.model_validate(batch)
    assert parsed.signer_kid == RINGS_SIM_KID
    assert parsed.events[0].prev_hash == GENESIS_PREV_HASH
    assert [event.seq for event in parsed.events] == list(range(1, len(parsed.events) + 1))
    assert parsed.chain_tip == chain_tip_of([event.model_dump() for event in parsed.events])
    unsigned = {key: value for key, value in batch.items() if key != "signature"}
    assert verify_es256(signer.public_key, canon(unsigned), batch["signature"])


def test_batch_id_is_deterministic_and_prefixed(signer: MockRingsSigner) -> None:
    batch = generate_batch("padded", 12, signer)
    assert batch["batch_id"].startswith("b_")
    assert len(batch["batch_id"]) == 10


@pytest.mark.parametrize("persona", PERSONAS)
@pytest.mark.parametrize("seed", [0, 1, 2, 3, 4])
def test_generated_batches_pass_all_integrity_checks(
    signer: MockRingsSigner, persona: str, seed: int
) -> None:
    batch = generate_batch(persona, seed, signer)
    checks = verify_batch_integrity(batch, signer.public_key)
    assert [check.name for check in checks] == [
        "batch_signature",
        "hash_chain",
        "timestamps",
        "artifact_hash",
    ]
    assert all(check.ok for check in checks), [
        check.model_dump() for check in checks if not check.ok
    ]


def test_genuine_shape(signer: MockRingsSigner) -> None:
    batch = generate_batch("genuine", 11, signer)
    sessions = {event["session_id"] for event in batch["events"]}
    assert 8 <= len(sessions) <= 12
    tasks = _tasks(batch)
    assert tasks
    for task in tasks:
        assert 500 <= task["interaction"]["gap_cv_milli"] <= 1200
        assert 20 <= task["interaction"]["actions"] <= 180
        seconds = _duration_seconds(task)
        assert seconds > DIFFICULTY_MIN_SECONDS[task["difficulty"]]
    assert not [event for event in batch["events"] if event["type"] == "idle"]
    d1_share = sum(1 for task in tasks if task["difficulty"] == 1) / len(tasks)
    assert d1_share < 0.70
    # Varied artifacts: no genuine pair reaches the R6 weak threshold (0.6).
    texts = [task["artifact"]["text"] for task in tasks]
    worst = max(
        _jaccard(texts[i], texts[j])
        for i in range(len(texts))
        for j in range(i + 1, len(texts))
    )
    assert worst < 0.6


def test_padded_shape(signer: MockRingsSigner) -> None:
    batch = generate_batch("padded", 5, signer)
    tasks = _tasks(batch)
    d1_share = sum(1 for task in tasks if task["difficulty"] == 1) / len(tasks)
    assert d1_share > 0.70

    by_session: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for event in batch["events"]:
        by_session[event["session_id"]].append(event)
    for events in by_session.values():
        session_start = _parse(events[0]["started_at"])
        session_end = _parse(events[-1]["ended_at"])
        total = (session_end - session_start).total_seconds()
        idle = sum(
            _duration_seconds(event) for event in events if event["type"] == "idle"
        )
        idle_share = idle / total
        assert 0.60 <= idle_share <= 0.88, idle_share

    # Near-duplicate sessions: copies of the same theme reach the strong threshold (0.8).
    texts = [task["artifact"]["text"] for task in tasks]
    themes: dict[str, list[str]] = defaultdict(list)
    for text in texts:
        themes[text.split(" run ")[0]].append(text)
    assert len(themes) == 3
    for theme_texts in themes.values():
        assert len(theme_texts) >= 4
        same_theme = [
            _jaccard(theme_texts[i], theme_texts[j])
            for i in range(len(theme_texts))
            for j in range(i + 1, len(theme_texts))
        ]
        assert min(same_theme) >= 0.8


def test_scripted_fake_shape(signer: MockRingsSigner) -> None:
    batch = generate_batch("scripted_fake", 2, signer)
    tasks = _tasks(batch)
    assert tasks
    for task in tasks:
        assert 20 <= task["interaction"]["gap_cv_milli"] <= 100
        assert _duration_seconds(task) <= DIFFICULTY_MIN_SECONDS[task["difficulty"]]

    by_session: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for task in tasks:
        by_session[task["session_id"]].append(task)
    assert 4 <= len(by_session) <= 6
    for events in by_session.values():
        assert len(events) >= 41  # more than 40 completed events ...
        span = _parse(events[-1]["ended_at"]) - _parse(events[0]["started_at"])
        assert span <= timedelta(hours=1)  # ... within 60 minutes

    texts = [task["artifact"]["text"] for task in tasks[:12]]
    for i in range(len(texts)):
        for j in range(i + 1, len(texts)):
            assert _jaccard(texts[i], texts[j]) >= 0.85


def test_genuine_fast_expert_shape(signer: MockRingsSigner) -> None:
    batch = generate_batch("genuine_fast_expert", 0, signer)
    tasks = _tasks(batch)
    assert tasks
    assert 6 <= len({event["session_id"] for event in batch["events"]}) <= 9
    for task in tasks:
        assert DIFFICULTY_MIN_SECONDS[task["difficulty"]] < _duration_seconds(task)
        assert 400 <= task["interaction"]["gap_cv_milli"] <= 900
        assert 25 <= task["interaction"]["actions"] <= 90
        assert task["difficulty"] in (2, 3, 4)
        assert task["skill_tags"][0] in ("python", "sql", "pandas")


def test_genuine_night_owl_shape(signer: MockRingsSigner) -> None:
    batch = generate_batch("genuine_night_owl", 3, signer)
    starts = [event for event in batch["events"] if event["type"] == "session_start"]
    assert 5 <= len(starts) <= 8
    for event in starts:
        hour = int(event["started_at"][11:13])
        assert 20 <= hour <= 23
    # The harder seeds include one over-18h cram session (tests R7); others do not.
    from sentinel.rules import run_rules
    from tests.helpers import context_from_signed_batch

    triggered = []
    for seed in range(20):
        other = generate_batch("genuine_night_owl", seed, signer)
        results = run_rules(context_from_signed_batch(other))
        if any(result.rule_id == "R7" and result.findings for result in results):
            triggered.append(seed)
    assert triggered
    assert len(triggered) < 20


def test_careful_faker_shape(signer: MockRingsSigner) -> None:
    batch = generate_batch("careful_faker", 0, signer)
    tasks = _tasks(batch)
    assert tasks
    for task in tasks:
        assert _duration_seconds(task) >= DIFFICULTY_MIN_SECONDS[task["difficulty"]]
        assert 25 <= task["interaction"]["actions"] <= 120
        assert 500 <= task["interaction"]["gap_cv_milli"] <= 1100
        assert task["skill_tags"][0] in ("data-cleaning", "sql", "visualization")
    by_session: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for event in batch["events"]:
        by_session[event["session_id"]].append(event)
    for events in by_session.values():
        session_start = _parse(events[0]["started_at"])
        session_end = _parse(events[-1]["ended_at"])
        total = (session_end - session_start).total_seconds()
        idle = sum(
            _duration_seconds(event) for event in events if event["type"] == "idle"
        )
        assert 0.20 <= idle / total <= 0.50
        idle_events = [event for event in events if event["type"] == "idle"]
        assert len(idle_events) == 1


def test_synthetic_source_and_rings_stub(signer: MockRingsSigner) -> None:
    source = SyntheticSource("genuine", 7, signer)
    assert isinstance(source, LogSource)
    batches = source.fetch_batches("u_demo_genuine")
    assert len(batches) == 1
    assert canon(_unsigned(batches[0])) == canon(_unsigned(generate_batch("genuine", 7, signer)))
    with pytest.raises(ValueError):
        source.fetch_batches("u_demo_padded")
    with pytest.raises(ValueError):
        SyntheticSource("unknown", 0, signer)

    with pytest.raises(NotImplementedError):
        RingsSource().fetch_batches("u_demo_genuine")


def test_synthetic_profiles_are_fictional_and_complete() -> None:
    assert set(_PROFILES) == set(PERSONAS)
    for persona in PERSONAS:
        profile = synthetic_profile(persona)
        assert profile["display_name"]
        assert profile["college"]
        assert (
            "Synthetic" in profile["college"]
            or "Sample" in profile["college"]
            or "Model" in profile["college"]
        )


def test_cli_single_batch_and_determinism(tmp_path: Path, keys_dir: Path) -> None:
    out_one = tmp_path / "one" / "batch.json"
    out_two = tmp_path / "two" / "batch.json"
    env = dict(os.environ, SENTINEL_KEYS_DIR=str(keys_dir))
    for target in (out_one, out_two):
        subprocess.run(
            [
                sys.executable,
                "-m",
                "sentinel.generator",
                "--persona",
                "genuine",
                "--seed",
                "7",
                "--out",
                str(target),
            ],
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )
    first = json.loads(out_one.read_text(encoding="utf-8"))
    second = json.loads(out_two.read_text(encoding="utf-8"))
    # Content is deterministic per seed; the ECDSA signature uses a fresh nonce.
    assert canon(_unsigned(first)) == canon(_unsigned(second))
    assert first["user_ref"] == "u_demo_genuine"
    LogBatch.model_validate(first)
    LogBatch.model_validate(second)


def test_cli_all_personas_seeds(tmp_path: Path, keys_dir: Path) -> None:
    out_dir = tmp_path / "dev"
    env = dict(os.environ, SENTINEL_KEYS_DIR=str(keys_dir))
    subprocess.run(
        [
            sys.executable,
            "-m",
            "sentinel.generator",
            "--all",
            "--seeds",
            "0-1",
            "--out",
            str(out_dir),
        ],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    files = sorted(path.name for path in out_dir.iterdir())
    expected = sorted(f"{persona}_{seed:04d}.json" for persona in PERSONAS for seed in (0, 1))
    assert files == expected


def test_cli_without_keys_fails_cleanly(tmp_path: Path) -> None:
    env = dict(os.environ, SENTINEL_KEYS_DIR=str(tmp_path / "no_keys"))
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "sentinel.generator",
            "--persona",
            "genuine",
            "--seed",
            "1",
            "--out",
            str(tmp_path / "batch.json"),
        ],
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 1
    assert "sentinel.keys init" in proc.stderr
    assert not (tmp_path / "batch.json").exists()


def test_seed_and_persona_validation(signer: MockRingsSigner) -> None:
    with pytest.raises(ValueError):
        generate_batch("unknown_persona", 0, signer)
    with pytest.raises(ValueError):
        generate_batch("genuine", -1, signer)
    with pytest.raises(ValueError):
        generate_batch("genuine", True, signer)  # type: ignore[arg-type]


def test_genesis_hash_is_sha256_of_empty() -> None:
    assert GENESIS_PREV_HASH == b64u(sha256(b""))
