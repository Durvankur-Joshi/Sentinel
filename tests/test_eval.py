"""D6 evaluation tests: metrics, Wilson CIs, baselines, ablations, tamper."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from sentinel.config import Settings
from sentinel.eval.metrics import (
    CaseResult,
    compute_metrics,
    rate_bp,
    summarize_trials,
    wilson_interval,
)
from sentinel.eval.run_eval import (
    B1_COUNT_THRESHOLD,
    baseline_count_only,
    baseline_signature_only,
    build_results_document,
    context_from_batch,
    evaluate_split,
    parse_seeds,
)
from sentinel.eval.tamper import TAMPER_CATEGORIES, run_tamper_harness
from sentinel.generator import MockRingsSigner, generate_batch
from sentinel.llm_review import ReviewOut
from tests.fakes import FakeClient, TextResponse

NOW = datetime(2026, 12, 29, 12, 0, 0, tzinfo=UTC)


def _blank_settings(**overrides) -> Settings:
    return Settings(_env_file=None, gemini_api_key="", **overrides)


def _case(persona: str, seed: int, status: str) -> CaseResult:
    label = "genuine" if persona.startswith("genuine") else "gaming"
    return CaseResult(
        persona=persona,
        seed=seed,
        label=label,  # type: ignore[arg-type]
        status=status,  # type: ignore[arg-type]
    )


def test_rate_bp_and_wilson_interval_bounds() -> None:
    assert rate_bp(1, 3) == 3333
    assert rate_bp(2, 3) == 6667
    assert rate_bp(0, 0) == 0
    low, high = wilson_interval(5, 10)
    assert 2300 <= low <= 2400
    assert 7600 <= high <= 7700
    low0, high0 = wilson_interval(0, 10)
    assert low0 == 0
    assert 2700 <= high0 <= 2800
    low10, high10 = wilson_interval(10, 10)
    assert 7200 <= low10 <= 7300
    assert high10 == 10000
    assert wilson_interval(0, 0) == (0, 0)
    with pytest.raises(ValueError):
        wilson_interval(11, 10)


def test_metrics_math_matches_spec_definitions() -> None:
    cases = [
        _case("genuine", 0, "verified"),
        _case("genuine", 1, "verified"),
        _case("genuine", 2, "verified"),
        _case("genuine", 3, "needs_review"),
        _case("genuine", 4, "flagged"),
        _case("padded", 0, "verified"),
        _case("padded", 1, "verified"),
        _case("padded", 2, "needs_review"),
        _case("padded", 3, "flagged"),
        _case("padded", 4, "flagged"),
    ]
    metrics = compute_metrics(cases)
    assert metrics.n == 10
    assert metrics.genuine == 5 and metrics.gaming == 5
    assert metrics.correct == 6
    assert metrics.validation_accuracy_bp == 6000
    assert metrics.false_positive_rate_bp == 2000  # only genuine flagged/unverifiable
    assert metrics.review_rate_bp == 2000
    assert metrics.gaming_miss_rate_bp == 4000
    assert metrics.true_positive == 3
    assert metrics.false_positive == 2  # genuine needs_review + flagged
    assert metrics.false_negative == 2
    assert metrics.true_negative == 3
    assert metrics.gaming_detection_precision_bp == 6000
    assert metrics.gaming_detection_recall_bp == 6000
    assert metrics.status_counts.verified == 5
    assert metrics.status_counts.needs_review == 2
    assert metrics.status_counts.flagged == 3
    assert metrics.status_counts.unverifiable == 0
    assert metrics.precision_ci95.low_bp < 6000 < metrics.precision_ci95.high_bp
    assert metrics.recall_ci95.low_bp < 6000 < metrics.recall_ci95.high_bp


def test_trials_requires_five_people_with_three_records() -> None:
    good = [[30.0, 45.0, 60.0], [20.0, 25.0, 30.0], [40.0, 50.0, 55.0],
            [35.0, 42.0, 48.0], [50.0, 61.0, 70.0]]
    summary = summarize_trials(good)
    assert summary.measured is True
    assert summary.participants == 5
    assert summary.median_seconds == 45.0
    assert summary.slowest_seconds == 70.0
    partial = summarize_trials(good[:4])
    assert partial.measured is False
    assert "at least 5" in (partial.reason or "")
    assert summarize_trials([]).measured is False


def test_baselines(signer: MockRingsSigner) -> None:
    assert baseline_count_only(B1_COUNT_THRESHOLD) == "verified"
    assert baseline_count_only(B1_COUNT_THRESHOLD - 1) == "flagged"
    batch = generate_batch("genuine", 0, signer)
    assert baseline_signature_only(batch, signer.public_key, now=NOW) == "verified"
    tampered = dict(batch)
    tampered["signature"] = batch["signature"][:-4] + "AAAA"
    assert baseline_signature_only(tampered, signer.public_key, now=NOW) == "unverifiable"


def test_parse_seeds() -> None:
    assert parse_seeds("0-2") == [0, 1, 2]
    assert parse_seeds("5,7,9") == [5, 7, 9]
    with pytest.raises(ValueError):
        parse_seeds("-1")
    with pytest.raises(ValueError):
        parse_seeds("3-1")


def test_evaluate_split_deterministic_and_hard_cases() -> None:
    personas = [
        "genuine",
        "padded",
        "scripted_fake",
        "genuine_fast_expert",
        "genuine_night_owl",
        "careful_faker",
    ]
    first = evaluate_split(
        personas=personas, seeds=[0, 1], include_llm=False, settings=_blank_settings(), tamper=False
    )
    second = evaluate_split(
        personas=personas, seeds=[0, 1], include_llm=False, settings=_blank_settings(), tamper=False
    )
    assert {name: result.model_dump() for name, result in first.systems.items()} == {
        name: result.model_dump() for name, result in second.systems.items()
    }
    a1 = first.systems["a1_rules_only"]
    assert a1.status == "completed"
    by = a1.by_persona
    assert by["genuine"].status_counts.verified == 2
    assert by["padded"].status_counts.needs_review == 2
    assert by["scripted_fake"].status_counts.flagged == 2
    assert by["genuine_fast_expert"].status_counts.verified == 2
    assert by["careful_faker"].status_counts.verified == 2
    assert by["careful_faker"].gaming_miss_rate_bp == 10000
    # B1 and B2 verify every generated profile, so gaming misses are total.
    for name in ("b1_count_only", "b2_signature_only"):
        system = first.systems[name]
        assert system.overall is not None
        assert system.overall.status_counts.verified == 12
        assert system.overall.gaming_miss_rate_bp == 10000
    assert first.systems["a2_rules_llm_no_humans"].status == "not_run"
    assert first.systems["full_rules_llm_human"].status == "not_run"


def test_evaluate_split_with_fake_llm_shows_a2_and_human_effect() -> None:
    calls: list[str] = []

    def handler(model: str, contents: object, config: object) -> TextResponse:
        calls.append(model)
        parsed = ReviewOut(verdict="inconsistent", confidence_bp=9000, findings=[])
        return TextResponse(parsed=parsed, text=parsed.model_dump_json())

    evaluation = evaluate_split(
        personas=["genuine", "padded"],
        seeds=[0],
        include_llm=True,
        settings=_blank_settings(sentinel_model="fake-primary"),
        llm_client=FakeClient(handler=handler),
        tamper=False,
    )
    a1 = evaluation.systems["a1_rules_only"]
    a2 = evaluation.systems["a2_rules_llm_no_humans"]
    full = evaluation.systems["full_rules_llm_human"]
    assert a1.overall is not None and a2.overall is not None and full.overall is not None
    assert a1.overall.status_counts.verified == 1
    assert a1.overall.status_counts.needs_review == 1
    # LLM says inconsistent for both triggered cases: both are forced to review.
    assert a2.status == "completed"
    assert a2.overall.status_counts.needs_review == 2
    assert a2.diagnostics["llm_triggered"] == 2
    assert a2.diagnostics["llm_used"] == 2
    assert a2.diagnostics["llm_forced_review"] == 2
    # Human oracle approves the genuine review box, rejects the gaming one.
    assert full.overall.status_counts.verified == 1
    assert full.overall.status_counts.flagged == 1
    assert full.diagnostics["human_approved"] == 1
    assert full.diagnostics["human_rejected"] == 1
    assert calls == ["fake-primary", "fake-primary"]


def test_evaluate_split_requires_llm_when_requested() -> None:
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        evaluate_split(
            personas=["genuine"],
            seeds=[0],
            include_llm=True,
            settings=_blank_settings(),
            tamper=False,
        )


def test_tamper_harness_200_records_100_percent_rejected() -> None:
    result = run_tamper_harness(records=200, seed=2026, now=NOW)
    assert result.records == 200
    assert result.baseline_valid == 200
    assert result.rejected == 200
    assert result.rejection_rate_bp == 10000
    assert result.target_met is True
    assert set(result.categories) == set(TAMPER_CATEGORIES)
    assert sum(category.tried for category in result.categories.values()) == 200
    assert all(category.tried >= 33 for category in result.categories.values())
    assert all(category.rejected == category.tried for category in result.categories.values())
    assert result.revealed_fields_per_presentation == 4
    assert result.fields_disclosed_total == 800


def test_context_from_batch_runs_real_features(signer: MockRingsSigner) -> None:
    batch = generate_batch("genuine", 0, signer)
    context = context_from_batch(batch)
    assert len(context.events) == len(batch["events"])
    assert len(context.completed_events) > 0


def test_build_results_document_shape() -> None:
    evaluation = evaluate_split(
        personas=["genuine", "padded"],
        seeds=[0, 1],
        include_llm=False,
        settings=_blank_settings(rules_version="test-rules"),
        tamper=True,
        tamper_records=6,
    )
    document = build_results_document(
        evaluation,
        split="dev",
        settings=_blank_settings(rules_version="test-rules"),
        git_commit="abc123",
        generated_at="2026-12-29T12:00:00Z",
    )
    payload = document.model_dump(mode="json")
    assert payload["schema_version"] == "sentinel-eval/1"
    assert payload["split"] == "dev"
    assert payload["seeds"] == {"first": 0, "last": 1, "per_persona": 2}
    assert payload["rules_version"] == "test-rules"
    assert payload["git_commit"] == "abc123"
    assert payload["tamper"]["target_met"] is True
    assert payload["fields_disclosed"]["average_revealed_fields"] == 4.0
    assert payload["verification_time"]["measured"] is False
    assert set(payload["systems"]) == {
        "b1_count_only",
        "b2_signature_only",
        "a1_rules_only",
        "a2_rules_llm_no_humans",
        "full_rules_llm_human",
    }
