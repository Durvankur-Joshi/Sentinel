"""Rule engine tests: positive, negative and boundary fixtures for R1-R8."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from sentinel.constants import DIFFICULTY_MIN_SECONDS, R6_REFERENCE_CORPUS_SIZE
from sentinel.features import format_ts, parse_ts
from sentinel.generator import generate_batch
from sentinel.generator.mock_signer import MockRingsSigner
from sentinel.rules import (
    RULE_TITLES,
    RULES,
    RuleContext,
    RuleResult,
    make_finding,
    r1_timing,
    r2_duration,
    r3_overlap,
    r4_padding,
    r5_duplicates,
    r6_copied,
    r7_bursts,
    r8_claims,
    run_rules,
    severity_for,
)
from sentinel.rules.base import format_bp
from sentinel.rules.reference_corpus import REFERENCE_ARTIFACTS
from tests.helpers import build_context, context_from_signed_batch, ev, t

R6_A = "alpha bravo charlie delta echo foxtrot golf hotel"  # 8 words -> 4 shingles
R6_STRONG = R6_A + " india"  # 5 shingles, 4 shared -> 4/5 = 8000 bp (strong)
R6_WEAK = R6_A + " india juliet"  # 6 shingles, 4 shared -> 4/6 = 6666 bp (weak)
R6_LOW = R6_A + " india juliet kilo"  # 7 shingles, 4 shared -> 4/7 = 5714 bp
R6_SHORT_A = "one two three four five six seven"  # 7 words -> 3 shingles
R6_WEAK_6000 = R6_SHORT_A + " eight nine"  # 5 shingles, 3 shared -> 3/5 = 6000 bp
R6_BELOW_6000 = R6_SHORT_A + " eight nine ten"  # 6 shingles, 3 shared -> 3/6 = 5000 bp


def _after(start: str, seconds: int) -> str:
    return format_ts(parse_ts(start) + timedelta(seconds=seconds))


def _single(result: RuleResult) -> object:
    assert len(result.findings) == 1
    return result.findings[0]


# --------------------------------------------------------------------------- R1


def test_r1_positive_scripted_timing_high_weight() -> None:
    specs = [
        ev(
            "s_a",
            "task_completed",
            t(f"09:{index:02d}:00"),
            t(f"09:{index:02d}:30"),
            success=True,
            actions=25,
            gap_cv_milli=100,
        )
        for index in range(10)
    ]
    context = build_context(specs)
    result = r1_timing.evaluate(context)
    finding = _single(result)
    assert finding.rule_id == "R1"
    assert finding.weight_bp == 3500
    assert finding.severity == "medium"  # 3500 is in the 2000-3999 medium band
    assert finding.evidence_refs == [event.event_id for event in context.events]
    assert "gap_cv_milli below 150" in finding.explanation
    assert "100.00%" in finding.explanation
    assert result.metrics == {
        "eligible_events": 10,
        "flagged_events": 10,
        "flagged_share_bp": 10000,
        "threshold_cv_milli": 150,
    }


def test_r1_boundary_cv_150_is_not_flagged() -> None:
    specs = [
        ev(
            "s_a",
            "task_completed",
            t(f"09:{index:02d}:00"),
            t(f"09:{index:02d}:30"),
            success=True,
            actions=20,
            gap_cv_milli=150,
        )
        for index in range(10)
    ]
    result = r1_timing.evaluate(build_context(specs))
    assert result.findings == []
    assert result.metrics["eligible_events"] == 10
    assert result.metrics["flagged_events"] == 0
    assert result.metrics["flagged_share_bp"] == 0


def test_r1_boundary_share_30_percent_is_low_weight() -> None:
    specs = []
    for index in range(10):
        cv = 149 if index < 3 else 150
        specs.append(
            ev(
                "s_a",
                "task_completed",
                t(f"09:{index:02d}:00"),
                t(f"09:{index:02d}:30"),
                success=True,
                actions=20,
                gap_cv_milli=cv,
            )
        )
    result = r1_timing.evaluate(build_context(specs))
    finding = _single(result)
    assert result.metrics["flagged_share_bp"] == 3000
    assert finding.weight_bp == 1500  # exactly 30% is not "over 30%"
    assert finding.severity == "low"
    assert len(finding.evidence_refs) == 3


def test_r1_over_30_percent_raises_weight() -> None:
    specs = []
    for index in range(10):
        cv = 149 if index < 4 else 150
        specs.append(
            ev(
                "s_a",
                "task_completed",
                t(f"09:{index:02d}:00"),
                t(f"09:{index:02d}:30"),
                success=True,
                actions=20,
                gap_cv_milli=cv,
            )
        )
    result = r1_timing.evaluate(build_context(specs))
    finding = _single(result)
    assert result.metrics["flagged_share_bp"] == 4000
    assert finding.weight_bp == 3500
    assert finding.severity == "medium"


def test_r1_requires_at_least_20_actions() -> None:
    specs = [
        # 19 actions with a machine-like gap is ignored.
        ev(
            "s_a",
            "task_completed",
            t("09:00:00"),
            t("09:00:30"),
            success=True,
            actions=19,
            gap_cv_milli=10,
        ),
        # 20 actions is eligible; one flagged out of one eligible -> high weight.
        ev(
            "s_a",
            "task_completed",
            t("09:01:00"),
            t("09:01:30"),
            success=True,
            actions=20,
            gap_cv_milli=149,
        ),
        ev(
            "s_a",
            "task_completed",
            t("09:02:00"),
            t("09:02:30"),
            success=True,
            actions=20,
            gap_cv_milli=150,
        ),
        ev("s_a", "idle", t("09:03:00"), t("09:03:30")),
    ]
    result = r1_timing.evaluate(build_context(specs))
    finding = _single(result)
    assert result.metrics["eligible_events"] == 2
    assert result.metrics["flagged_events"] == 1
    assert result.metrics["flagged_share_bp"] == 5000
    assert finding.weight_bp == 3500
    assert finding.evidence_refs == ["e_000002"]


def test_r1_no_eligible_events_is_clean() -> None:
    context = build_context([ev("s_a", "session_start", t("09:00:00"), t("09:00:00"))])
    result = r1_timing.evaluate(context)
    assert result.findings == []
    assert result.metrics["eligible_events"] == 0


# --------------------------------------------------------------------------- R2


def test_r2_positive_impossible_duration_high_weight() -> None:
    specs = [
        ev(
            "s_a",
            "task_completed",
            t(f"09:{index:02d}:00"),
            _after(t(f"09:{index:02d}:00"), 29),
            success=True,
        )
        for index in range(10)
    ]
    result = r2_duration.evaluate(build_context(specs))
    finding = _single(result)
    assert finding.weight_bp == 2500
    assert finding.severity == "medium"
    assert result.metrics == {
        "completed_events": 10,
        "flagged_events": 10,
        "flagged_share_bp": 10000,
    }
    assert "finished below the minimum duration" in finding.explanation


@pytest.mark.parametrize(("difficulty", "minimum"), sorted(DIFFICULTY_MIN_SECONDS.items()))
def test_r2_boundary_minimum_duration_allowed_one_second_less_flagged(
    difficulty: int, minimum: int
) -> None:
    start = t("09:00:00")
    specs = [
        ev(
            "s_a",
            "task_completed",
            start,
            _after(start, minimum),
            difficulty=difficulty,
            success=True,
        ),
        ev(
            "s_a",
            "task_completed",
            t("10:00:00"),
            _after(t("10:00:00"), minimum - 1),
            difficulty=difficulty,
            success=True,
        ),
    ]
    result = r2_duration.evaluate(build_context(specs))
    finding = _single(result)
    assert result.metrics["completed_events"] == 2
    assert result.metrics["flagged_events"] == 1
    assert finding.evidence_refs == ["e_000002"]


def test_r2_boundary_share_20_percent_is_low_weight() -> None:
    specs = []
    for index in range(5):
        start = t(f"09:{index:02d}:00")
        seconds = 29 if index == 0 else 30
        specs.append(
            ev("s_a", "task_completed", start, _after(start, seconds), success=True)
        )
    result = r2_duration.evaluate(build_context(specs))
    finding = _single(result)
    assert result.metrics["flagged_share_bp"] == 2000  # exactly 20%
    assert finding.weight_bp == 1000
    assert finding.severity == "low"
    assert finding.evidence_refs == ["e_000001"]


def test_r2_over_20_percent_raises_weight() -> None:
    specs = []
    for index in range(6):
        start = t(f"09:{index:02d}:00")
        seconds = 29 if index < 2 else 30
        specs.append(
            ev("s_a", "task_completed", start, _after(start, seconds), success=True)
        )
    result = r2_duration.evaluate(build_context(specs))
    finding = _single(result)
    assert result.metrics["flagged_share_bp"] == 3333
    assert finding.weight_bp == 2500


def test_r2_ignores_non_completed_events() -> None:
    start = t("09:00:00")
    specs = [
        ev("s_a", "session_start", start, start),
        ev("s_a", "idle", start, _after(start, 1)),  # 1 second idle, not work
        ev("s_a", "task_completed", start, _after(start, 300), success=True),
        ev("s_a", "task_completed", t("09:10:00"), _after(t("09:10:00"), 300), success=True),
        ev("s_a", "session_end", t("09:20:00"), t("09:20:00")),
    ]
    result = r2_duration.evaluate(build_context(specs))
    assert result.findings == []
    assert result.metrics["completed_events"] == 2


def test_r2_workflow_and_problem_events_count_as_completed() -> None:
    specs = [
        ev("s_a", "task_completed", t("09:00:00"), _after(t("09:00:00"), 30), success=True),
        ev("s_a", "task_completed", t("09:02:00"), _after(t("09:02:00"), 30), success=True),
        ev("s_a", "task_completed", t("09:04:00"), _after(t("09:04:00"), 30), success=True),
        ev("s_a", "task_completed", t("09:06:00"), _after(t("09:06:00"), 30), success=True),
        ev(
            "s_a",
            "problem_solved",
            t("09:08:00"),
            _after(t("09:08:00"), 10),
            difficulty=3,
            success=True,
        ),
    ]
    result = r2_duration.evaluate(build_context(specs))
    finding = _single(result)
    assert result.metrics["completed_events"] == 5
    assert result.metrics["flagged_share_bp"] == 2000  # 1 of 5, boundary
    assert finding.weight_bp == 1000
    assert finding.evidence_refs == ["e_000005"]


# --------------------------------------------------------------------------- R3


def test_r3_positive_overlap_over_5_percent() -> None:
    specs = [
        ev("s_a", "session_start", t("09:00:00"), t("09:00:00")),
        ev("s_a", "task_completed", t("09:00:00"), t("09:00:40"), success=True),
        ev("s_a", "task_completed", t("09:00:30"), t("09:01:10"), success=True),
        ev("s_a", "session_end", t("09:01:40"), t("09:01:40")),
    ]
    result = r3_overlap.evaluate(build_context(specs))
    finding = _single(result)
    assert finding.weight_bp == 2000
    assert finding.severity == "medium"
    assert finding.evidence_refs == ["e_000001", "e_000002", "e_000003", "e_000004"]
    assert "s_a (10.00%)" in finding.explanation
    assert result.metrics == {
        "sessions": 1,
        "offending_sessions": 1,
        "max_overlap_share_bp": 1000,
        "threshold_bp": 500,
    }


def _r3_pair(second_start_clock: str) -> RuleContext:
    return build_context(
        [
            ev("s_a", "session_start", t("09:00:00"), t("09:00:00")),
            ev("s_a", "task_completed", t("09:00:00"), t("09:02:00"), success=True),
            ev("s_a", "task_completed", t(second_start_clock), t("09:03:10"), success=True),
            ev("s_a", "session_end", t("09:16:40"), t("09:16:40")),  # span = 1000 s
        ]
    )


def test_r3_boundary_exactly_5_percent_is_allowed() -> None:
    # 09:01:10..09:02:00 = 50 s of a 1000 s session = exactly 500 bp.
    result = r3_overlap.evaluate(_r3_pair("09:01:10"))
    assert result.findings == []
    assert result.metrics["max_overlap_share_bp"] == 500


def test_r3_one_second_more_overlap_triggers() -> None:
    result = r3_overlap.evaluate(_r3_pair("09:01:09"))
    finding = _single(result)
    assert result.metrics["max_overlap_share_bp"] == 510
    assert finding.weight_bp == 2000
    assert "s_a (5.10%)" in finding.explanation


def test_r3_reports_only_offending_sessions() -> None:
    specs = [
        ev("s_a", "session_start", t("09:00:00"), t("09:00:00")),
        ev("s_a", "task_completed", t("09:00:00"), t("09:00:40"), success=True),
        ev("s_a", "task_completed", t("09:00:30"), t("09:01:10"), success=True),
        ev("s_a", "session_end", t("09:01:40"), t("09:01:40")),
        ev("s_b", "session_start", t("10:00:00"), t("10:00:00")),
        ev("s_b", "task_completed", t("10:00:00"), t("10:00:40"), success=True),
        ev("s_b", "task_completed", t("10:00:40"), t("10:01:20"), success=True),
        ev("s_b", "session_end", t("10:01:40"), t("10:01:40")),
    ]
    result = r3_overlap.evaluate(build_context(specs))
    finding = _single(result)
    assert result.metrics["sessions"] == 2
    assert result.metrics["offending_sessions"] == 1
    assert finding.evidence_refs == ["e_000001", "e_000002", "e_000003", "e_000004"]
    assert "s_b" not in finding.explanation


def test_r3_no_overlap_is_clean() -> None:
    specs = [
        ev("s_a", "session_start", t("09:00:00"), t("09:00:00")),
        ev("s_a", "task_completed", t("09:00:00"), t("09:00:40"), success=True),
        ev("s_a", "task_completed", t("09:00:40"), t("09:01:20"), success=True),
        ev("s_a", "session_end", t("09:01:40"), t("09:01:40")),
    ]
    result = r3_overlap.evaluate(build_context(specs))
    assert result.findings == []
    assert result.metrics["max_overlap_share_bp"] == 0


# --------------------------------------------------------------------------- R4


def _r4_idle(idle_seconds: int) -> RuleResult:
    end = _after(t("09:00:00"), 1000)
    specs = [
        ev("s_a", "session_start", t("09:00:00"), t("09:00:00")),
        ev("s_a", "idle", t("09:00:00"), _after(t("09:00:00"), idle_seconds)),
        ev("s_a", "session_end", end, end),
    ]
    return r4_padding.evaluate(build_context(specs))


def test_r4_positive_idle_over_60_percent() -> None:
    result = _r4_idle(601)
    finding = _single(result)
    assert finding.weight_bp == 2000
    assert finding.severity == "medium"
    assert finding.evidence_refs == ["e_000002"]
    assert "idle time is 60.10% of session time (over 60%)" in finding.explanation
    assert "difficulty 1" not in finding.explanation
    assert result.metrics["idle_share_bp"] == 6010
    assert result.metrics["d1_share_bp"] == 0
    assert result.metrics["total_span_s"] == 1000
    assert result.metrics["total_idle_s"] == 601


def test_r4_boundary_idle_exactly_60_percent_is_allowed() -> None:
    result = _r4_idle(600)
    assert result.findings == []
    assert result.metrics["idle_share_bp"] == 6000


def _r4_d1(d1_count: int, d2_count: int) -> RuleResult:
    specs = []
    for index in range(d1_count + d2_count):
        start = t(f"09:{index:02d}:00")
        difficulty = 1 if index < d1_count else 2
        specs.append(
            ev(
                "s_a",
                "task_completed",
                start,
                _after(start, 30),
                difficulty=difficulty,
                success=True,
            )
        )
    return r4_padding.evaluate(build_context(specs))


def test_r4_boundary_d1_exactly_70_percent_is_allowed() -> None:
    result = _r4_d1(7, 3)
    assert result.findings == []
    assert result.metrics["d1_share_bp"] == 7000
    assert result.metrics["idle_share_bp"] == 0


def test_r4_positive_d1_over_70_percent() -> None:
    result = _r4_d1(8, 2)
    finding = _single(result)
    assert finding.weight_bp == 2000
    assert "80.00% of completed tasks are difficulty 1 (over 70%)" in finding.explanation
    assert "idle time" not in finding.explanation
    assert result.metrics["d1_share_bp"] == 8000
    assert result.metrics["completed_events"] == 10
    assert result.metrics["d1_events"] == 8
    assert finding.evidence_refs == [f"e_{index:06d}" for index in range(1, 9)]


def test_r4_aggregates_across_sessions_instead_of_per_session() -> None:
    # Overall 3 of 4 completed tasks are difficulty 1 (75% > 70%) even though
    # session s_b alone is only 66.67%.
    flagged = r4_padding.evaluate(
        build_context(
            [
                ev("s_a", "task_completed", t("09:00:00"), t("09:00:30"), success=True),
                ev(
                    "s_b",
                    "task_completed",
                    t("10:00:00"),
                    t("10:00:30"),
                    difficulty=1,
                    success=True,
                ),
                ev(
                    "s_b",
                    "task_completed",
                    t("10:02:00"),
                    t("10:02:30"),
                    difficulty=1,
                    success=True,
                ),
                ev(
                    "s_b",
                    "task_completed",
                    t("10:04:00"),
                    t("10:04:30"),
                    difficulty=2,
                    success=True,
                ),
            ]
        )
    )
    assert flagged.findings
    assert flagged.metrics["completed_events"] == 4
    assert flagged.metrics["d1_events"] == 3
    assert flagged.metrics["d1_share_bp"] == 7500
    assert flagged.metrics["sessions"] == 2

    # s_a alone is 100% d1, but overall it is 1 of 4 = 25% -> clean.
    clean = r4_padding.evaluate(
        build_context(
            [
                ev("s_a", "task_completed", t("09:00:00"), t("09:00:30"), success=True),
                ev(
                    "s_b",
                    "task_completed",
                    t("10:00:00"),
                    t("10:00:30"),
                    difficulty=2,
                    success=True,
                ),
                ev(
                    "s_b",
                    "task_completed",
                    t("10:02:00"),
                    t("10:02:30"),
                    difficulty=2,
                    success=True,
                ),
                ev(
                    "s_b",
                    "task_completed",
                    t("10:04:00"),
                    t("10:04:30"),
                    difficulty=2,
                    success=True,
                ),
            ]
        )
    )
    assert clean.findings == []
    assert clean.metrics["d1_share_bp"] == 2500


def test_r4_both_signals_make_one_finding() -> None:
    specs = [
        ev("s_a", "session_start", t("09:00:00"), t("09:00:00")),
        ev("s_a", "idle", t("09:00:00"), t("09:10:01")),  # 601 s idle
        ev("s_a", "task_completed", t("09:10:01"), t("09:10:31"), success=True),
        ev("s_a", "task_completed", t("09:11:01"), t("09:11:31"), success=True),
        ev("s_a", "session_end", t("09:16:40"), t("09:16:40")),  # span 1000 s
    ]
    result = r4_padding.evaluate(build_context(specs))
    finding = _single(result)
    assert finding.weight_bp == 2000
    assert "idle time" in finding.explanation
    assert "difficulty 1" in finding.explanation
    assert finding.evidence_refs == ["e_000002", "e_000003", "e_000004"]
    assert result.metrics["idle_share_bp"] == 6010
    assert result.metrics["d1_share_bp"] == 10000


def test_r4_empty_session_is_clean() -> None:
    result = r4_padding.evaluate(
        build_context([ev("s_a", "session_start", t("09:00:00"), t("09:00:00"))])
    )
    assert result.findings == []
    assert result.metrics["idle_share_bp"] == 0
    assert result.metrics["d1_share_bp"] == 0


# --------------------------------------------------------------------------- R5


def test_r5_positive_duplicate_artifact() -> None:
    specs = [
        ev(
            "s_a",
            "task_completed",
            t("09:00:00"),
            t("09:01:00"),
            success=True,
            artifact="same text",
        ),
        ev(
            "s_a",
            "task_completed",
            t("09:02:00"),
            t("09:03:00"),
            success=True,
            artifact="other text",
        ),
        ev(
            "s_a",
            "task_completed",
            t("09:04:00"),
            t("09:05:00"),
            success=True,
            artifact="same text",
        ),
    ]
    result = r5_duplicates.evaluate(build_context(specs))
    finding = _single(result)
    assert finding.weight_bp == 4000
    assert finding.severity == "high"
    assert finding.evidence_refs == ["e_000001", "e_000003"]
    assert "appears in 2 events" in finding.explanation
    assert result.metrics == {
        "artifact_events": 3,
        "duplicate_groups": 1,
        "duplicate_events": 2,
        "max_copies": 2,
    }


def test_r5_negative_distinct_artifacts() -> None:
    specs = [
        ev("s_a", "task_completed", t("09:00:00"), t("09:01:00"), success=True, artifact="first"),
        ev("s_a", "task_completed", t("09:02:00"), t("09:03:00"), success=True, artifact="second"),
        ev("s_a", "task_completed", t("09:04:00"), t("09:05:00"), success=True, artifact="third"),
        ev("s_a", "task_completed", t("09:06:00"), t("09:07:00"), success=True),
    ]
    result = r5_duplicates.evaluate(build_context(specs))
    assert result.findings == []
    assert result.metrics == {
        "artifact_events": 3,
        "duplicate_groups": 0,
        "duplicate_events": 0,
        "max_copies": 0,
    }


def test_r5_multiple_groups_three_copies_and_log_order() -> None:
    specs = [
        ev("s_a", "task_completed", t("09:00:00"), t("09:01:00"), success=True, artifact="alpha"),
        ev("s_a", "task_completed", t("09:02:00"), t("09:03:00"), success=True, artifact="beta"),
        ev("s_a", "task_completed", t("09:04:00"), t("09:05:00"), success=True, artifact="alpha"),
        ev("s_a", "task_completed", t("09:06:00"), t("09:07:00"), success=True, artifact="beta"),
        ev("s_a", "task_completed", t("09:08:00"), t("09:09:00"), success=True, artifact="gamma"),
        ev("s_a", "task_completed", t("09:10:00"), t("09:11:00"), success=True, artifact="alpha"),
    ]
    result = r5_duplicates.evaluate(build_context(specs))
    finding = _single(result)
    assert result.metrics == {
        "artifact_events": 6,
        "duplicate_groups": 2,
        "duplicate_events": 5,
        "max_copies": 3,
    }
    assert finding.evidence_refs == [
        "e_000001",
        "e_000002",
        "e_000003",
        "e_000004",
        "e_000006",
    ]
    assert "appears in 3 events" in finding.explanation
    assert "appears in 2 events" in finding.explanation


# --------------------------------------------------------------------------- R6


def _r6(*texts: str) -> RuleResult:
    specs = [
        ev(
            "s_a",
            "task_completed",
            t(f"09:{index:02d}:00"),
            _after(t(f"09:{index:02d}:00"), 60),
            success=True,
            artifact=text,
        )
        for index, text in enumerate(texts)
    ]
    return r6_copied.evaluate(build_context(specs))


def test_r6_jaccard_basis_point_boundaries() -> None:
    assert r6_copied.jaccard_bp(r6_copied.shingles(R6_A), r6_copied.shingles(R6_STRONG)) == 8000
    assert r6_copied.jaccard_bp(r6_copied.shingles(R6_A), r6_copied.shingles(R6_WEAK)) == 6666
    assert r6_copied.jaccard_bp(r6_copied.shingles(R6_A), r6_copied.shingles(R6_LOW)) == 5714
    assert (
        r6_copied.jaccard_bp(
            r6_copied.shingles(R6_SHORT_A), r6_copied.shingles(R6_WEAK_6000)
        )
        == 6000
    )
    assert (
        r6_copied.jaccard_bp(
            r6_copied.shingles(R6_SHORT_A), r6_copied.shingles(R6_BELOW_6000)
        )
        == 5000
    )
    assert r6_copied.jaccard_bp(frozenset(), r6_copied.shingles(R6_A)) == 0


def test_r6_strong_at_exactly_80_percent() -> None:
    result = _r6(R6_A, R6_STRONG)
    finding = _single(result)
    assert finding.weight_bp == 4000
    assert finding.severity == "high"
    assert finding.evidence_refs == ["e_000001", "e_000002"]
    assert "strong copy" in finding.explanation
    assert "80.00%" in finding.explanation
    assert result.metrics == {
        "artifact_events": 2,
        "artifacts_compared": 2,
        "pairs_compared": 1,
        "strong_pairs": 1,
        "weak_pairs": 0,
        "reference_matches": 0,
        "strong_reference_matches": 0,
        "max_jaccard_bp": 8000,
    }


def test_r6_weak_similarity() -> None:
    result = _r6(R6_A, R6_WEAK)
    finding = _single(result)
    assert finding.weight_bp == 1500
    assert finding.severity == "low"
    assert "weak similarity" in finding.explanation
    assert result.metrics["weak_pairs"] == 1
    assert result.metrics["strong_pairs"] == 0
    assert result.metrics["max_jaccard_bp"] == 6666


def test_r6_weak_at_exactly_60_percent() -> None:
    result = _r6(R6_SHORT_A, R6_WEAK_6000)
    finding = _single(result)
    assert finding.weight_bp == 1500
    assert result.metrics["max_jaccard_bp"] == 6000


def test_r6_below_weak_threshold_is_clean() -> None:
    result = _r6(R6_SHORT_A, R6_BELOW_6000)
    assert result.findings == []
    assert result.metrics["max_jaccard_bp"] == 5000
    assert result.metrics["weak_pairs"] == 0

    lower = _r6(R6_A, R6_LOW)
    assert lower.findings == []
    assert lower.metrics["max_jaccard_bp"] == 5714


def test_r6_strong_match_wins_over_weak_and_cites_strong_events() -> None:
    result = _r6(R6_A, R6_STRONG, R6_SHORT_A, R6_WEAK_6000)
    finding = _single(result)
    assert finding.weight_bp == 4000
    assert finding.evidence_refs == ["e_000001", "e_000002"]
    assert result.metrics["strong_pairs"] == 1
    assert result.metrics["weak_pairs"] == 1
    assert result.metrics["max_jaccard_bp"] == 8000


def test_r6_short_artifacts_without_5_grams_are_ignored() -> None:
    result = _r6("one two three four", "five six seven eight", "one two three four")
    assert result.findings == []
    assert result.metrics["artifact_events"] == 3
    assert result.metrics["artifacts_compared"] == 0
    assert result.metrics["pairs_compared"] == 0


def test_r6_unicode_tokenisation_is_safe() -> None:
    text = "नमस्ते दुनिया यह एक परीक्षण है"
    result = _r6(text, text)
    finding = _single(result)
    assert finding.weight_bp == 4000
    assert result.metrics["max_jaccard_bp"] == 10000


def test_r6_reference_corpus_has_50_distinct_invented_items() -> None:
    assert R6_REFERENCE_CORPUS_SIZE == 50
    assert len(REFERENCE_ARTIFACTS) == 50
    assert len(set(REFERENCE_ARTIFACTS)) == 50
    for item in REFERENCE_ARTIFACTS:
        assert len(item.split()) >= 20
        assert r6_copied.shingles(item)


def test_r6_strong_match_against_reference_corpus() -> None:
    result = _r6(REFERENCE_ARTIFACTS[0], "completely unrelated short note about weather")
    finding = _single(result)
    assert finding.weight_bp == 4000
    assert finding.evidence_refs == ["e_000001"]
    assert result.metrics["reference_matches"] == 1
    assert result.metrics["strong_reference_matches"] == 1
    assert result.metrics["pairs_compared"] == 1
    assert result.metrics["max_jaccard_bp"] == 10000
    assert "reference corpus" in finding.explanation


def test_r6_weak_match_against_reference_corpus() -> None:
    reference = REFERENCE_ARTIFACTS[1]
    shingle_count = len(r6_copied.shingles(reference))
    appended = " ".join(f"zq{index}" for index in range(shingle_count // 2))
    text = f"{reference} {appended}"
    similarity = r6_copied.jaccard_bp(r6_copied.shingles(reference), r6_copied.shingles(text))
    assert 6000 <= similarity < 8000  # sanity check on the fixture itself
    result = _r6(text)
    finding = _single(result)
    assert finding.weight_bp == 1500
    assert finding.evidence_refs == ["e_000001"]
    assert result.metrics["reference_matches"] == 1
    assert result.metrics["strong_reference_matches"] == 0
    assert result.metrics["max_jaccard_bp"] == similarity


def test_r6_reference_corpus_never_trips_genuine_dev_batches(
    signer: MockRingsSigner,
) -> None:
    for seed in range(20):
        context = context_from_signed_batch(generate_batch("genuine", seed, signer))
        result = r6_copied.evaluate(context)
        assert result.findings == [], (seed, result.metrics)
        assert result.metrics["max_jaccard_bp"] < 6000


# --------------------------------------------------------------------------- R7


def _completed_at(
    session_id: str, moment: datetime, *, seconds: int = 5
) -> dict[str, object]:
    return ev(
        session_id,
        "task_completed",
        format_ts(moment),
        format_ts(moment + timedelta(seconds=seconds)),
        success=True,
    )


def test_r7_boundary_exactly_40_in_60_minutes_is_allowed() -> None:
    base = parse_ts(t("09:00:00"))
    specs = [_completed_at("s_a", base + timedelta(seconds=10 * index)) for index in range(41)]
    specs.pop()  # 40 events, starts span 390 s
    result = r7_bursts.evaluate(build_context(specs))
    assert result.findings == []
    assert result.metrics["max_completed_in_60min"] == 40
    assert result.metrics["max_stretch_s"] == 18 * 3600


def test_r7_41_in_60_minutes_is_flagged() -> None:
    base = parse_ts(t("09:00:00"))
    specs = [_completed_at("s_a", base + timedelta(seconds=10 * index)) for index in range(41)]
    result = r7_bursts.evaluate(build_context(specs))
    finding = _single(result)
    assert finding.weight_bp == 2500
    assert finding.severity == "medium"
    assert result.metrics["max_completed_in_60min"] == 41
    assert len(finding.evidence_refs) == 41
    assert "41 completed events fall inside one 60-minute window (over 40)" in finding.explanation
    assert "continuous stretch" not in finding.explanation


def test_r7_window_is_inclusive_at_exactly_60_minutes() -> None:
    start = parse_ts(t("09:00:00"))
    late = parse_ts(t("10:00:00"))
    assert (late - start).total_seconds() == 3600
    boundary = [_completed_at("s_a", start)] + [
        _completed_at("s_a", late) for _ in range(39)
    ]
    allowed = r7_bursts.evaluate(build_context(boundary))
    assert allowed.findings == []
    assert allowed.metrics["max_completed_in_60min"] == 40

    flagged = r7_bursts.evaluate(
        build_context(boundary + [_completed_at("s_a", late)])
    )
    assert _single(flagged).weight_bp == 2500
    assert flagged.metrics["max_completed_in_60min"] == 41


def test_r7_events_spread_over_more_than_60_minutes_are_clean() -> None:
    start = parse_ts(t("09:00:00"))
    late = parse_ts(t("10:00:01"))
    specs = [_completed_at("s_a", start) for _ in range(20)] + [
        _completed_at("s_a", late) for _ in range(20)
    ]
    result = r7_bursts.evaluate(build_context(specs))
    assert result.findings == []
    assert result.metrics["max_completed_in_60min"] == 20


def test_r7_non_completed_events_do_not_count_toward_the_hour() -> None:
    start = parse_ts(t("09:00:00"))
    specs: list[dict[str, object]] = [
        ev(
            "s_a",
            "idle",
            format_ts(start + timedelta(seconds=10 * i)),
            format_ts(start + timedelta(seconds=10 * i + 5)),
        )
        for i in range(45)
    ]
    specs += [
        _completed_at("s_a", start + timedelta(seconds=600 + 60 * i))
        for i in range(3)
    ]
    result = r7_bursts.evaluate(build_context(specs))
    assert result.findings == []
    assert result.metrics["completed_events"] == 3
    assert result.metrics["max_completed_in_60min"] == 3


def test_r7_boundary_exactly_18_hours_is_allowed() -> None:
    specs = [
        ev("s_a", "task_completed", t("09:00:00", day=1), t("09:01:00", day=1), success=True),
        ev("s_a", "task_completed", t("12:00:00", day=1), t("12:01:00", day=1), success=True),
        ev("s_a", "task_completed", t("15:00:00", day=1), t("15:01:00", day=1), success=True),
        ev("s_a", "task_completed", t("18:00:00", day=1), t("18:01:00", day=1), success=True),
        ev("s_a", "task_completed", t("21:00:00", day=1), t("21:01:00", day=1), success=True),
        ev("s_a", "task_completed", t("00:00:00", day=2), t("00:01:00", day=2), success=True),
        # 09:00 day 1 -> 03:00 day 2 is exactly 18 h; gaps are all under 6 h.
        ev("s_a", "task_completed", t("02:59:00", day=2), t("03:00:00", day=2), success=True),
    ]
    allowed = r7_bursts.evaluate(build_context(specs))
    assert allowed.findings == []
    assert allowed.metrics["longest_stretch_s"] == 18 * 3600

    over = [
        *specs[:-1],
        ev(
            "s_a",
            "task_completed",
            t("02:59:01", day=2),
            t("03:00:01", day=2),
            success=True,
        ),
    ]
    flagged = r7_bursts.evaluate(build_context(over))
    finding = _single(flagged)
    assert finding.weight_bp == 2500
    assert flagged.metrics["longest_stretch_s"] == 18 * 3600 + 1
    assert "over 18 h" in finding.explanation
    assert finding.evidence_refs == [f"e_{index:06d}" for index in range(1, 8)]


def test_r7_gap_over_6_hours_resets_the_stretch() -> None:
    cluster = [
        (t("09:00:00", day=1), t("09:01:00", day=1)),
        (t("15:00:00", day=1), t("15:01:00", day=1)),
        (t("21:00:00", day=1), t("21:01:00", day=1)),
    ]
    specs = [
        ev("s_a", "task_completed", start, end, success=True) for start, end in cluster
    ]
    broken = specs + [
        ev("s_a", "task_completed", t("09:00:00", day=2), t("09:01:00", day=2), success=True),
        # gap from day 1 21:01 to day 2 09:00 is 11 h 59 m -> a real break
        ev("s_a", "task_completed", t("15:00:00", day=2), t("15:01:00", day=2), success=True),
        ev("s_a", "task_completed", t("21:00:00", day=2), t("21:01:00", day=2), success=True),
    ]
    result = r7_bursts.evaluate(build_context(broken))
    assert result.findings == []
    assert result.metrics["longest_stretch_s"] == 12 * 3600 + 60

    # Bridging the night with a 03:00 event keeps every gap <= 6 h: 36 h 1 m.
    bridged = specs + [
        ev("s_a", "task_completed", t("03:00:00", day=2), t("03:01:00", day=2), success=True),
    ] + broken[3:]
    result = r7_bursts.evaluate(build_context(bridged))
    finding = _single(result)
    assert finding.weight_bp == 2500
    assert result.metrics["longest_stretch_s"] == 36 * 3600 + 60


def test_r7_gap_of_exactly_6_hours_does_not_reset() -> None:
    # Each event starts exactly 6 h after the previous one ended; "more than
    # 6 hours" is required for a break, so this is one 30 h 6 m stretch.
    specs = [
        ev("s_a", "task_completed", t("09:00:00", day=1), t("09:01:00", day=1), success=True),
        ev("s_a", "task_completed", t("15:01:00", day=1), t("15:02:00", day=1), success=True),
        ev("s_a", "task_completed", t("21:02:00", day=1), t("21:03:00", day=1), success=True),
        ev("s_a", "task_completed", t("03:03:00", day=2), t("03:04:00", day=2), success=True),
        ev("s_a", "task_completed", t("09:04:00", day=2), t("09:05:00", day=2), success=True),
        ev("s_a", "task_completed", t("15:05:00", day=2), t("15:06:00", day=2), success=True),
    ]
    result = r7_bursts.evaluate(build_context(specs))
    finding = _single(result)
    assert result.metrics["longest_stretch_s"] == 30 * 3600 + 6 * 60
    assert "continuous stretch" in finding.explanation


def test_r7_criteria_together_produce_one_finding() -> None:
    base = parse_ts(t("09:00:00", day=1))
    specs = [_completed_at("s_a", base + timedelta(seconds=10 * index)) for index in range(41)]
    # 41 events end at 09:06:45. Chain events with gaps under 6 h across 18 h.
    tail = [
        (datetime(2026, 11, 1, 14, 59, 0, tzinfo=UTC), 60),
        (datetime(2026, 11, 1, 20, 52, 0, tzinfo=UTC), 60),
        (datetime(2026, 11, 2, 2, 45, 0, tzinfo=UTC), 60),
        (datetime(2026, 11, 2, 3, 0, 1, tzinfo=UTC), 1),
    ]
    specs += [_completed_at("s_a", moment, seconds=seconds) for moment, seconds in tail]
    result = r7_bursts.evaluate(build_context(specs))
    finding = _single(result)
    assert finding.weight_bp == 2500
    assert result.metrics["max_completed_in_60min"] == 41
    assert result.metrics["longest_stretch_s"] == 18 * 3600 + 2
    assert "60-minute window" in finding.explanation
    assert "continuous stretch" in finding.explanation
    assert finding.evidence_refs == [
        event.event_id for event in build_context(specs).events
    ]


# --------------------------------------------------------------------------- R8


def _r8_skill_event(
    start: str, *, success: bool, skill: str = "python"
) -> dict[str, object]:
    return ev(
        "s_a",
        "task_completed",
        start,
        _after(start, 60),
        success=success,
        skill_tags=(skill,),
    )


def test_r8_positive_skill_with_fewer_than_3_successes() -> None:
    specs = [
        _r8_skill_event(t("09:00:00"), success=True),
        _r8_skill_event(t("09:05:00"), success=True),
        _r8_skill_event(t("09:10:00"), success=False),
    ]
    result = r8_claims.evaluate(build_context(specs))
    finding = _single(result)
    assert finding.weight_bp == 1500
    assert finding.severity == "low"
    assert finding.evidence_refs == ["e_000001", "e_000002", "e_000003"]
    assert "python (2 successful event(s))" in finding.explanation
    assert "difficulty jump" not in finding.explanation
    assert result.metrics == {
        "skills_claimed": 1,
        "skills_under_supported": 1,
        "difficulty_jump_pairs": 0,
    }


def test_r8_boundary_3_successes_is_supported() -> None:
    specs = [
        _r8_skill_event(t("09:00:00"), success=True),
        _r8_skill_event(t("09:05:00"), success=True),
        _r8_skill_event(t("09:10:00"), success=True),
    ]
    result = r8_claims.evaluate(build_context(specs))
    assert result.findings == []
    assert result.metrics["skills_claimed"] == 1
    assert result.metrics["skills_under_supported"] == 0


def test_r8_skill_with_zero_successes_is_flagged() -> None:
    specs = [_r8_skill_event(t("09:00:00"), success=False, skill="sql")]
    result = r8_claims.evaluate(build_context(specs))
    finding = _single(result)
    assert finding.weight_bp == 1500
    assert "sql (0 successful event(s))" in finding.explanation


def test_r8_tags_on_non_completed_events_do_not_claim_a_skill() -> None:
    specs = [
        ev("s_a", "idle", t("08:00:00"), t("08:10:00"), skill_tags=("rust",)),
        ev("s_a", "session_start", t("08:10:00"), t("08:10:00"), skill_tags=("rust",)),
        _r8_skill_event(t("09:00:00"), success=True),
        _r8_skill_event(t("09:05:00"), success=True),
        _r8_skill_event(t("09:10:00"), success=True),
    ]
    result = r8_claims.evaluate(build_context(specs))
    assert result.findings == []
    assert result.metrics["skills_claimed"] == 1


def test_r8_boundary_difficulty_jump_3_within_exactly_7_days() -> None:
    specs = [
        ev(
            "s_a",
            "task_completed",
            t("09:00:00", day=1),
            _after(t("09:00:00", day=1), 60),
            difficulty=1,
            success=True,
        ),
        ev(
            "s_a",
            "task_completed",
            t("09:00:00", day=8),  # exactly 7 days later
            _after(t("09:00:00", day=8), 60),
            difficulty=4,
            success=True,
        ),
    ]
    result = r8_claims.evaluate(build_context(specs))
    finding = _single(result)
    assert finding.weight_bp == 1500
    assert finding.evidence_refs == ["e_000001", "e_000002"]
    assert "1 difficulty jump(s) of 3+ levels within 7 days" in finding.explanation
    assert "largest jump: 3 levels" in finding.explanation
    assert result.metrics["difficulty_jump_pairs"] == 1


def test_r8_jump_outside_7_days_or_smaller_jump_is_clean() -> None:
    late = [
        ev(
            "s_a",
            "task_completed",
            t("09:00:00", day=1),
            _after(t("09:00:00", day=1), 60),
            difficulty=1,
            success=True,
        ),
        ev(
            "s_a",
            "task_completed",
            t("09:00:01", day=8),  # 7 days + 1 second: just outside the window
            _after(t("09:00:01", day=8), 60),
            difficulty=4,
            success=True,
        ),
    ]
    assert r8_claims.evaluate(build_context(late)).findings == []

    small_jump = [
        ev(
            "s_a",
            "task_completed",
            t("09:00:00", day=1),
            _after(t("09:00:00", day=1), 60),
            difficulty=1,
            success=True,
        ),
        ev(
            "s_a",
            "task_completed",
            t("09:00:00", day=2),
            _after(t("09:00:00", day=2), 60),
            difficulty=3,  # jump of 2, not 3+
            success=True,
        ),
    ]
    assert r8_claims.evaluate(build_context(small_jump)).findings == []

    five_to_two = [
        ev(
            "s_a",
            "task_completed",
            t("09:00:00", day=1),
            _after(t("09:00:00", day=1), 60),
            difficulty=5,
            success=True,
        ),
        ev(
            "s_a",
            "task_completed",
            t("09:00:00", day=2),
            _after(t("09:00:00", day=2), 60),
            difficulty=2,  # drops in difficulty are not jumps
            success=True,
        ),
    ]
    assert r8_claims.evaluate(build_context(five_to_two)).findings == []


def test_r8_other_3_level_jump_and_both_signals_combined() -> None:
    single = [
        ev(
            "s_a",
            "task_completed",
            t("09:00:00", day=1),
            _after(t("09:00:00", day=1), 60),
            difficulty=2,
            success=True,
        ),
        ev(
            "s_a",
            "problem_solved",
            t("10:00:00", day=3),
            _after(t("10:00:00", day=3), 60),
            difficulty=5,  # 2 -> 5 is a jump of 3
            success=True,
        ),
    ]
    only_jump = r8_claims.evaluate(build_context(single))
    assert _single(only_jump).weight_bp == 1500
    assert only_jump.metrics["difficulty_jump_pairs"] == 1

    combined = [
        _r8_skill_event(t("09:00:00", day=1), success=True),  # d1, python
        _r8_skill_event(t("10:00:00", day=1), success=True),  # d1, python
        _r8_skill_event(t("11:00:00", day=1), success=False),  # d1, python
        ev(
            "s_a",
            "task_completed",
            t("09:00:00", day=2),
            _after(t("09:00:00", day=2), 60),
            difficulty=4,
            success=True,
        ),
    ]
    result = r8_claims.evaluate(build_context(combined))
    finding = _single(result)
    assert finding.weight_bp == 1500
    assert "python (2 successful event(s))" in finding.explanation
    assert "3 difficulty jump(s)" in finding.explanation
    assert result.metrics["skills_under_supported"] == 1
    assert result.metrics["difficulty_jump_pairs"] == 3
    assert finding.evidence_refs == ["e_000001", "e_000002", "e_000003", "e_000004"]


# --------------------------------------------------------------------------- registry


def test_registry_runs_r1_to_r8_in_order() -> None:
    context = build_context([ev("s_a", "session_start", t("09:00:00"), t("09:00:00"))])
    results = run_rules(context)
    assert [result.rule_id for result in results] == [
        "R1",
        "R2",
        "R3",
        "R4",
        "R5",
        "R6",
        "R7",
        "R8",
    ]
    assert all(result.findings == [] for result in results)
    assert list(RULES) == [f"R{number}" for number in range(1, 9)]
    assert set(RULE_TITLES) == set(RULES)
    assert all(title for title in RULE_TITLES.values())


def test_registry_subset_and_unknown_rule() -> None:
    context = build_context([ev("s_a", "session_start", t("09:00:00"), t("09:00:00"))])
    subset = run_rules(context, ["R5", "R1"])
    assert [result.rule_id for result in subset] == ["R5", "R1"]
    with pytest.raises(KeyError, match="R99"):
        run_rules(context, ["R99"])


def test_severity_and_weight_helpers() -> None:
    assert severity_for(0) == "low"
    assert severity_for(1999) == "low"
    assert severity_for(2000) == "medium"
    assert severity_for(3999) == "medium"
    assert severity_for(4000) == "high"
    finding = make_finding("R5", 4000, "because", ["e_000001"])
    assert finding.severity == "high"
    assert format_bp(0) == "0.00%"
    assert format_bp(3333) == "33.33%"
    assert format_bp(10000) == "100.00%"
    assert "R1" in RULE_TITLES


def test_rule_results_declare_metrics_for_every_rule() -> None:
    context = build_context([ev("s_a", "session_start", t("09:00:00"), t("09:00:00"))])
    for result in run_rules(context):
        assert isinstance(result.metrics, dict)
        assert all(isinstance(value, int) for value in result.metrics.values())
