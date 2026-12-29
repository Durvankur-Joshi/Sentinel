"""Synthetic log batch generator for the demo + hard-case personas (spec 14).

Deterministic per (persona, seed). Timestamps are placed relative to a fixed
anchor date [ASSUMPTION] so the dev/test splits are reproducible forever and
every generated event is already in the past. Session and event ids carry the
batch token (the first 8 hex chars of the seed hash) so several batches can
live in one database without colliding.

Personas (v1):
- genuine:       ~4 weeks, 8-12 sessions, varied gap CV 0.5-1.2, lognormal
                 durations (median 3/10/25/60/120 min by difficulty, sigma 0.4),
                 success 72-94%, varied artifacts.
- padded:        >70% difficulty-1 tasks, idle share 65-85%, near-duplicate
                 artifacts from three themes (one number changed per copy).
- scripted_fake: gap CV 0.02-0.1, durations below the difficulty minimum,
                 42-50 completed tasks within about 20 minutes (40+/hour),
                 one artifact template with one number changed per copy.

Hard cases (D6, spec 14):
- genuine_fast_expert: fast but real work — durations just above the R2
                 minimums, natural gap CV, focused skills; tests false
                 positives (R1/R2 must stay silent).
- genuine_night_owl: night sessions; roughly a third of the seeds contain
                 one long cram session over the R7 18-hour line; tests the
                 burst/stretch rule and reports its false-positive cost
                 honestly.
- careful_faker: jittered timing, legal durations, original varied
                 artifacts, volume padded with easy tasks kept just under the
                 R4 thresholds; the rules are expected to miss it and the
                 evaluation reports that openly (spec 16).
"""

from __future__ import annotations

import hashlib
import math
import random
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sentinel.canon import canon
from sentinel.constants import DIFFICULTY_MIN_SECONDS, GENESIS_PREV_HASH
from sentinel.crypto import b64u, sha256
from sentinel.generator import artifacts
from sentinel.generator.mock_signer import MockRingsSigner

PERSONAS: tuple[str, ...] = (
    "genuine",
    "padded",
    "scripted_fake",
    "genuine_fast_expert",
    "genuine_night_owl",
    "careful_faker",
)

# Skill pools used by the hard-case personas (kept small on purpose: the
# fast expert practises a few skills, the careful faker repeats easy ones).
EXPERT_SKILLS: tuple[str, ...] = ("python", "sql", "pandas")
FAKER_SKILLS: tuple[str, ...] = ("data-cleaning", "sql", "visualization")
CRAM_SHARE_PCT = 10  # share of night-owl seeds with one over-18h cram session

# [ASSUMPTION] Fixed reference end of the synthetic 4-week work window.
ANCHOR_END = datetime(2026, 12, 1, 18, 0, 0, tzinfo=UTC)
WINDOW_DAYS = 28

# Lognormal median durations in seconds by difficulty (spec section 14).
MEDIAN_SECONDS: dict[int, int] = {1: 180, 2: 600, 3: 1500, 4: 3600, 5: 7200}
SIGMA = 0.4

SKILLS: tuple[str, ...] = (
    "python",
    "data-cleaning",
    "sql",
    "pandas",
    "visualization",
    "statistics",
    "web-scraping",
)
TASK_TYPES: tuple[str, ...] = ("task_completed", "workflow_built", "problem_solved")


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _day_start(day_index: int) -> datetime:
    """Midnight UTC of the `day_index`-th day inside the 4-week window."""
    anchor_midnight = ANCHOR_END.replace(hour=0, minute=0, second=0, microsecond=0)
    return anchor_midnight - timedelta(days=WINDOW_DAYS - day_index)


def _make_event(
    *,
    session_id: str,
    etype: str,
    started: datetime,
    ended: datetime,
    skill_tags: list[str] | tuple[str, ...] = (),
    difficulty: int = 1,
    interaction: dict[str, int] | None = None,
    artifact: dict[str, Any] | None = None,
    outcome: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build one event before `event_id`, `seq` and `prev_hash` are chained on."""
    return {
        "session_id": session_id,
        "type": etype,
        "started_at": _iso(started),
        "ended_at": _iso(ended),
        "skill_tags": list(skill_tags),
        "difficulty": difficulty,
        "interaction": interaction,
        "artifact": artifact,
        "outcome": outcome,
    }


def _interaction(
    rng: random.Random,
    *,
    actions: tuple[int, int],
    cv_milli: tuple[int, int],
    gap_mean_ms: tuple[int, int],
) -> dict[str, int]:
    return {
        "actions": rng.randint(*actions),
        "gap_mean_ms": rng.randint(*gap_mean_ms),
        "gap_cv_milli": rng.randint(*cv_milli),
    }


def _outcome(rng: random.Random, success_rate_pct: int) -> dict[str, Any]:
    total = rng.randint(3, 6)
    success = rng.randint(1, 100) <= success_rate_pct
    passed = total if success else rng.randint(0, total - 1)
    return {"success": success, "checks_passed": passed, "checks_total": total}


def _start_time(rng: random.Random, day_index: int) -> datetime:
    return _day_start(day_index) + timedelta(
        hours=rng.randint(9, 17),
        minutes=rng.randint(0, 59),
        seconds=rng.randint(0, 59),
    )


def _genuine_events(rng: random.Random, prefix: str) -> list[dict[str, Any]]:
    """Genuine worker: consistent rhythm, long enough tasks, varied artifacts."""
    n_sessions = rng.randint(8, 12)
    days = sorted(rng.sample(range(WINDOW_DAYS), n_sessions))
    success_rate = rng.randint(72, 94)
    events: list[dict[str, Any]] = []
    work_index = 0
    for index, day in enumerate(days, start=1):
        session_id = f"s_{prefix}_{index:02d}"
        cursor = _start_time(rng, day)
        events.append(
            _make_event(
                session_id=session_id, etype="session_start", started=cursor, ended=cursor
            )
        )
        for _ in range(rng.randint(2, 4)):
            work_index += 1
            difficulty = rng.choices([1, 2, 3, 4, 5], weights=[2, 5, 7, 5, 3])[0]
            median = MEDIAN_SECONDS[difficulty]
            drawn = int(round(rng.lognormvariate(math.log(median), SIGMA)))
            duration = max(DIFFICULTY_MIN_SECONDS[difficulty] + 30, drawn)
            start = cursor + timedelta(seconds=rng.randint(2, 10))
            end = start + timedelta(seconds=duration)
            cursor = end
            skill = rng.choice(SKILLS)
            tags = [skill]
            if rng.randint(1, 100) <= 30:
                other = rng.choice(SKILLS)
                if other != skill:
                    tags.append(other)
            kind, text = artifacts.genuine_artifact(rng, skill, work_index)
            events.append(
                _make_event(
                    session_id=session_id,
                    etype=rng.choices(TASK_TYPES, weights=[7, 2, 1])[0],
                    started=start,
                    ended=end,
                    skill_tags=tags,
                    difficulty=difficulty,
                    interaction=_interaction(
                        rng,
                        actions=(20, 180),
                        cv_milli=(500, 1200),
                        gap_mean_ms=(2000, 8000),
                    ),
                    artifact=artifacts.make_artifact(kind, text),
                    outcome=_outcome(rng, success_rate),
                )
            )
        events.append(
            _make_event(session_id=session_id, etype="session_end", started=cursor, ended=cursor)
        )
    return events


def _padded_events(rng: random.Random, prefix: str) -> list[dict[str, Any]]:
    """Padded profile: mostly difficulty 1, long idle stretches, copied content."""
    n_sessions = rng.randint(10, 14)
    days = sorted(rng.sample(range(WINDOW_DAYS), n_sessions))
    success_rate = rng.randint(86, 96)
    events: list[dict[str, Any]] = []
    variant = 0
    for index, day in enumerate(days, start=1):
        session_id = f"s_{prefix}_{index:02d}"
        session_start = _start_time(rng, day)
        cursor = session_start
        events.append(
            _make_event(
                session_id=session_id, etype="session_start", started=cursor, ended=cursor
            )
        )
        d1_share_bp = rng.randint(8200, 9400)
        n_tasks = rng.randint(4, 7)
        for _ in range(n_tasks):
            variant += 1
            theme_index = (variant - 1) % len(artifacts.PADDED_THEMES)
            difficulty = 1 if rng.randint(1, 10000) <= d1_share_bp else 2
            if difficulty == 1:
                duration = rng.randint(45, 240)
            else:
                duration = rng.randint(120, 600)
            start = cursor + timedelta(seconds=rng.randint(2, 8))
            end = start + timedelta(seconds=duration)
            cursor = end
            kind, text = artifacts.padded_artifact(theme_index, variant)
            events.append(
                _make_event(
                    session_id=session_id,
                    etype=rng.choices(TASK_TYPES, weights=[8, 1, 1])[0],
                    started=start,
                    ended=end,
                    skill_tags=[artifacts.PADDED_THEME_SKILLS[theme_index]],
                    difficulty=difficulty,
                    interaction=_interaction(
                        rng,
                        actions=(20, 120),
                        cv_milli=(450, 1100),
                        gap_mean_ms=(2000, 7000),
                    ),
                    artifact=artifacts.make_artifact(kind, text),
                    outcome=_outcome(rng, success_rate),
                )
            )
        # Idle share of session time: 65-85% [TUNE], computed with integers.
        active_seconds = max(1, int((cursor - session_start).total_seconds()))
        idle_pct = rng.randint(65, 85)
        idle_seconds = max(
            1, (active_seconds * idle_pct + (99 - idle_pct)) // (100 - idle_pct)
        )
        if idle_seconds > 120 and rng.randint(0, 1) == 1:
            parts = [idle_seconds // 2, idle_seconds - idle_seconds // 2]
        else:
            parts = [idle_seconds]
        for part in parts:
            start = cursor + timedelta(seconds=rng.randint(1, 5))
            end = start + timedelta(seconds=part)
            cursor = end
            events.append(
                _make_event(session_id=session_id, etype="idle", started=start, ended=end)
            )
        events.append(
            _make_event(session_id=session_id, etype="session_end", started=cursor, ended=cursor)
        )
    return events


def _scripted_fake_events(rng: random.Random, prefix: str) -> list[dict[str, Any]]:
    """Scripted fake: machine-like rhythm, too-short tasks, burst, template artifacts."""
    n_sessions = rng.randint(4, 6)
    days = sorted(rng.sample(range(WINDOW_DAYS), n_sessions))
    events: list[dict[str, Any]] = []
    variant = 0
    fake_skills = ("data-cleaning", "sql", "pandas")
    for index, day in enumerate(days, start=1):
        session_id = f"s_{prefix}_{index:02d}"
        cursor = _start_time(rng, day)
        events.append(
            _make_event(
                session_id=session_id, etype="session_start", started=cursor, ended=cursor
            )
        )
        gap_mean_ms = rng.randint(800, 1400)
        base_cv = rng.randint(25, 95)
        for _ in range(rng.randint(42, 50)):
            variant += 1
            difficulty = 1 if rng.randint(1, 100) <= 80 else 2
            minimum = DIFFICULTY_MIN_SECONDS[difficulty]
            # Durations at or below the R2 minimum: 55-95% of it.
            duration = max(5, rng.randint(minimum * 55 // 100, minimum * 95 // 100))
            start = cursor + timedelta(seconds=1)
            end = start + timedelta(seconds=duration)
            cursor = end
            kind, text = artifacts.fake_artifact(variant)
            events.append(
                _make_event(
                    session_id=session_id,
                    etype="task_completed",
                    started=start,
                    ended=end,
                    skill_tags=[rng.choice(fake_skills)],
                    difficulty=difficulty,
                    interaction={
                        "actions": rng.randint(20, 40),
                        "gap_mean_ms": gap_mean_ms + rng.randint(-20, 20),
                        "gap_cv_milli": max(10, min(100, base_cv + rng.randint(-5, 5))),
                    },
                    artifact=artifacts.make_artifact(kind, text),
                    outcome=_outcome(rng, 97),
                )
            )
        events.append(
            _make_event(session_id=session_id, etype="session_end", started=cursor, ended=cursor)
        )
    return events


def _genuine_fast_expert_events(rng: random.Random, prefix: str) -> list[dict[str, Any]]:
    """Fast expert: every task above its R2 minimum, natural rhythm, few skills.

    Durations sit at 115-180% of the difficulty minimum, so R2 must stay
    silent; gap CV 400-900 and 25-90 actions keep R1 silent. Skills are drawn
    from a focused pool with difficulties 2-4 (no 3-level jumps, so R8's jump
    signal cannot fire) and enough successes per skill that the <3-successes
    signal rarely fires.
    """
    n_sessions = rng.randint(6, 9)
    days = sorted(rng.sample(range(WINDOW_DAYS), n_sessions))
    success_rate = rng.randint(88, 98)
    events: list[dict[str, Any]] = []
    work_index = 0
    for index, day in enumerate(days, start=1):
        session_id = f"s_{prefix}_{index:02d}"
        cursor = _day_start(day) + timedelta(
            hours=rng.randint(9, 18), minutes=rng.randint(0, 59)
        )
        events.append(
            _make_event(
                session_id=session_id, etype="session_start", started=cursor, ended=cursor
            )
        )
        for _ in range(rng.randint(3, 5)):
            work_index += 1
            difficulty = rng.choices([2, 3, 4], weights=[5, 7, 5])[0]
            minimum = DIFFICULTY_MIN_SECONDS[difficulty]
            duration = minimum + (minimum * rng.randint(15, 80)) // 100
            start = cursor + timedelta(seconds=rng.randint(2, 10))
            end = start + timedelta(seconds=duration)
            cursor = end
            skill = rng.choice(EXPERT_SKILLS)
            kind, text = artifacts.genuine_artifact(rng, skill, work_index)
            events.append(
                _make_event(
                    session_id=session_id,
                    etype=rng.choices(TASK_TYPES, weights=[7, 2, 1])[0],
                    started=start,
                    ended=end,
                    skill_tags=[skill],
                    difficulty=difficulty,
                    interaction=_interaction(
                        rng,
                        actions=(25, 90),
                        cv_milli=(400, 900),
                        gap_mean_ms=(1500, 5000),
                    ),
                    artifact=artifacts.make_artifact(kind, text),
                    outcome=_outcome(rng, success_rate),
                )
            )
        events.append(
            _make_event(session_id=session_id, etype="session_end", started=cursor, ended=cursor)
        )
    return events


def _genuine_night_owl_events(rng: random.Random, prefix: str) -> list[dict[str, Any]]:
    """Night owl: real work at night; some seeds cram past the R7 18-hour line.

    Sessions start in the evening and last a few hours. When the seed draws a
    cram night (about CRAM_SHARE_PCT of seeds, deterministic per seed), the
    first session runs 19-21 hours with no gap over 6 hours, which R7 flags
    honestly — that cost is reported in the evaluation instead of being tuned
    away.
    """
    n_sessions = rng.randint(5, 8)
    days = sorted(rng.sample(range(WINDOW_DAYS), n_sessions))
    success_rate = rng.randint(74, 93)
    cram = rng.randint(1, 100) <= CRAM_SHARE_PCT
    cram_done = False
    events: list[dict[str, Any]] = []
    work_index = 0
    for index, day in enumerate(days, start=1):
        session_id = f"s_{prefix}_{index:02d}"
        cursor = _day_start(day) + timedelta(
            hours=rng.randint(20, 23), minutes=rng.randint(0, 59)
        )
        events.append(
            _make_event(
                session_id=session_id, etype="session_start", started=cursor, ended=cursor
            )
        )
        if cram and not cram_done:
            cram_done = True
            target_span = rng.randint(19, 21) * 3600
            elapsed = 0
            while elapsed < target_span:
                work_index += 1
                difficulty = rng.choices([1, 2, 3, 4, 5], weights=[3, 6, 7, 5, 3])[0]
                median = MEDIAN_SECONDS[difficulty]
                drawn = int(round(rng.lognormvariate(math.log(median), SIGMA)))
                duration = max(DIFFICULTY_MIN_SECONDS[difficulty] + 30, drawn)
                start = cursor + timedelta(seconds=rng.randint(300, 1800))
                end = start + timedelta(seconds=duration)
                cursor = end
                elapsed = int((cursor - session_start_of(events, session_id)).total_seconds())
                skill = rng.choice(SKILLS)
                kind, text = artifacts.genuine_artifact(rng, skill, work_index)
                events.append(
                    _make_event(
                        session_id=session_id,
                        etype=rng.choices(TASK_TYPES, weights=[7, 2, 1])[0],
                        started=start,
                        ended=end,
                        skill_tags=[skill],
                        difficulty=difficulty,
                        interaction=_interaction(
                            rng,
                            actions=(20, 160),
                            cv_milli=(500, 1200),
                            gap_mean_ms=(2000, 8000),
                        ),
                        artifact=artifacts.make_artifact(kind, text),
                        outcome=_outcome(rng, success_rate),
                    )
                )
        else:
            for _ in range(rng.randint(3, 6)):
                work_index += 1
                difficulty = rng.choices([1, 2, 3, 4, 5], weights=[2, 5, 7, 5, 3])[0]
                median = MEDIAN_SECONDS[difficulty]
                drawn = int(round(rng.lognormvariate(math.log(median), SIGMA)))
                duration = max(DIFFICULTY_MIN_SECONDS[difficulty] + 30, drawn)
                start = cursor + timedelta(seconds=rng.randint(2, 10))
                end = start + timedelta(seconds=duration)
                cursor = end
                skill = rng.choice(SKILLS)
                kind, text = artifacts.genuine_artifact(rng, skill, work_index)
                events.append(
                    _make_event(
                        session_id=session_id,
                        etype=rng.choices(TASK_TYPES, weights=[7, 2, 1])[0],
                        started=start,
                        ended=end,
                        skill_tags=[skill],
                        difficulty=difficulty,
                        interaction=_interaction(
                            rng,
                            actions=(20, 160),
                            cv_milli=(500, 1200),
                            gap_mean_ms=(2000, 8000),
                        ),
                        artifact=artifacts.make_artifact(kind, text),
                        outcome=_outcome(rng, success_rate),
                    )
                )
        events.append(
            _make_event(session_id=session_id, etype="session_end", started=cursor, ended=cursor)
        )
    return events


def session_start_of(
    events: list[dict[str, Any]], session_id: str
) -> datetime:
    """Timestamp of the session_start event of `session_id` (helper for cram span)."""
    for event in events:
        if event["session_id"] == session_id and event["type"] == "session_start":
            return datetime.strptime(event["started_at"], "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=UTC
            )
    raise ValueError(f"no session_start event for {session_id!r}")


def _careful_faker_events(rng: random.Random, prefix: str) -> list[dict[str, Any]]:
    """Careful faker: everything the rules measure is kept just inside legal bounds.

    Jittered timing (gap CV 500-1100, human action counts), durations above
    the R2 minimums, original varied artifacts (no R5/R6 hits), easy-task and
    idle shares just under the R4 lines, no bursts. The deterministic rules
    are expected to verify this profile most of the time — the evaluation
    reports the miss rate openly (spec 14/16).
    """
    n_sessions = rng.randint(10, 14)
    days = sorted(rng.sample(range(WINDOW_DAYS), n_sessions))
    success_rate = rng.randint(85, 97)
    events: list[dict[str, Any]] = []
    work_index = 0
    for index, day in enumerate(days, start=1):
        session_id = f"s_{prefix}_{index:02d}"
        session_start = _day_start(day) + timedelta(
            hours=rng.randint(9, 19), minutes=rng.randint(0, 59)
        )
        cursor = session_start
        events.append(
            _make_event(
                session_id=session_id, etype="session_start", started=cursor, ended=cursor
            )
        )
        d1_share_bp = rng.randint(4500, 6200)  # per session, keeping aggregate under R4's 7000
        for _ in range(rng.randint(5, 9)):
            work_index += 1
            difficulty = 1 if rng.randint(1, 10000) <= d1_share_bp else 2
            if difficulty == 1:
                duration = rng.randint(90, 240)  # minimum 30
            else:
                duration = rng.randint(300, 900)  # minimum 90
            start = cursor + timedelta(seconds=rng.randint(2, 8))
            end = start + timedelta(seconds=duration)
            cursor = end
            skill = rng.choice(FAKER_SKILLS)
            kind, text = artifacts.genuine_artifact(rng, skill, work_index)
            events.append(
                _make_event(
                    session_id=session_id,
                    etype=rng.choices(TASK_TYPES, weights=[7, 2, 1])[0],
                    started=start,
                    ended=end,
                    skill_tags=[skill],
                    difficulty=difficulty,
                    interaction=_interaction(
                        rng,
                        actions=(25, 120),
                        cv_milli=(500, 1100),
                        gap_mean_ms=(2000, 8000),
                    ),
                    artifact=artifacts.make_artifact(kind, text),
                    outcome=_outcome(rng, success_rate),
                )
            )
        # Idle share 25-45% of session time, under R4's 60% line.
        active_seconds = max(1, int((cursor - session_start).total_seconds()))
        idle_pct = rng.randint(25, 45)
        idle_seconds = max(
            1, (active_seconds * idle_pct + (99 - idle_pct)) // (100 - idle_pct)
        )
        start = cursor + timedelta(seconds=rng.randint(1, 5))
        end = start + timedelta(seconds=idle_seconds)
        cursor = end
        events.append(
            _make_event(session_id=session_id, etype="idle", started=start, ended=end)
        )
        events.append(
            _make_event(session_id=session_id, etype="session_end", started=cursor, ended=cursor)
        )
    return events


_BUILDERS: dict[str, Callable[[random.Random, str], list[dict[str, Any]]]] = {
    "genuine": _genuine_events,
    "padded": _padded_events,
    "scripted_fake": _scripted_fake_events,
    "genuine_fast_expert": _genuine_fast_expert_events,
    "genuine_night_owl": _genuine_night_owl_events,
    "careful_faker": _careful_faker_events,
}


def chain_events(events: list[dict[str, Any]], prefix: str) -> list[dict[str, Any]]:
    """Attach event_id, seq and prev_hash; each event links to the previous event's hash."""
    chained: list[dict[str, Any]] = []
    prev_hash = GENESIS_PREV_HASH
    for seq, raw in enumerate(events, start=1):
        event = {
            "event_id": f"e_{prefix}_{seq:06d}",
            "seq": seq,
            "prev_hash": prev_hash,
            **raw,
        }
        chained.append(event)
        prev_hash = b64u(sha256(canon(event)))
    return chained


def chain_tip_of(events: list[dict[str, Any]]) -> str:
    """b64u(sha256(canon(last event)))."""
    return b64u(sha256(canon(events[-1])))


def batch_token(persona: str, seed: int) -> str:
    """First 8 hex chars of sha256("sentinel:{persona}:{seed}"); prefixes ids."""
    if persona not in _BUILDERS:
        raise ValueError(f"unknown persona {persona!r}; expected one of {PERSONAS}")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be a non-negative integer")
    return hashlib.sha256(f"sentinel:{persona}:{seed}".encode()).hexdigest()[:8]


def batch_id_for(persona: str, seed: int) -> str:
    """Batch id for a persona and seed without building the whole batch."""
    return "b_" + batch_token(persona, seed)


def generate_batch(
    persona: str, seed: int, signer: MockRingsSigner
) -> dict[str, Any]:
    """Generate one signed synthetic batch, deterministic per (persona, seed)."""
    token = batch_token(persona, seed)
    rng = random.Random(f"sentinel:{persona}:{seed}")
    chained = chain_events(_BUILDERS[persona](rng, token), token)
    batch_id = "b_" + token
    unsigned: dict[str, Any] = {
        "batch_id": batch_id,
        "user_ref": f"u_demo_{persona}",
        "events": chained,
        "chain_tip": chain_tip_of(chained),
        "signer_kid": signer.kid,
    }
    signature = signer.sign_batch(unsigned)
    return {**unsigned, "signature": signature}
