"""D6 evaluation CLI: baselines, ablations, tamper test and frozen results.

Examples:
    python -m sentinel.eval.run_eval --split dev
    python -m sentinel.eval.run_eval --split test --out sentinel/eval/results/test.json
    python -m sentinel.eval.run_eval --split test --llm      # adds A2 and Full

Protocol (spec 14): tune parameters on dev seeds 0-99 only; freeze the code,
then run once on test seeds 1000-1299 per persona and commit the JSON.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from cryptography.hazmat.primitives.asymmetric import ec
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from sentinel.config import Settings, get_settings
from sentinel.db import create_db_engine, init_db, make_session_factory, utc_now_iso
from sentinel.eval.metrics import (
    ALL_PERSONAS,
    CaseResult,
    Metrics,
    PersonaMetrics,
    VerificationTrials,
    label_for,
    summarize_cases,
    summarize_trials,
)
from sentinel.eval.tamper import EVAL_NOW, TamperResult, run_tamper_harness
from sentinel.features import compute_batch_features, parse_ts
from sentinel.generator import MockRingsSigner, generate_batch
from sentinel.ingest import verify_batch_integrity
from sentinel.llm_review import LLMReviewOutcome, run_llm_review
from sentinel.router import route_status
from sentinel.rules import RuleContext, RuleEvent, RuleFinding, run_rules
from sentinel.schemas import LogBatch
from sentinel.scoring import score_findings

B1_COUNT_THRESHOLD = 8  # [ASSUMPTION] count-only baseline: >= 8 completed tasks
SPLIT_SEEDS: dict[str, range] = {
    "dev": range(0, 100),
    "test": range(1000, 1300),
}
SYSTEM_NAMES: tuple[str, ...] = (
    "b1_count_only",
    "b2_signature_only",
    "a1_rules_only",
    "a2_rules_llm_no_humans",
    "full_rules_llm_human",
)
LLM_SKIP_REASONS: tuple[str, ...] = (
    "not_triggered",
    "no_api_key",
    "client_error",
    "model_error",
    "invalid_response",
)


class SystemResult(BaseModel):
    """One system's metrics, per-persona breakdown and diagnostics."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["completed", "not_run"]
    reason: str | None = None
    overall: Metrics | None = None
    by_persona: dict[str, PersonaMetrics] = {}
    diagnostics: dict[str, int] = {}


class SeedSpec(BaseModel):
    """Which seeds were evaluated."""

    model_config = ConfigDict(extra="forbid")

    first: int
    last: int
    per_persona: int


class FieldsDisclosed(BaseModel):
    """Average number of revealed fields per presentation (spec 14)."""

    model_config = ConfigDict(extra="forbid")

    measured: bool
    source: str
    presentations: int = 0
    revealed_fields_total: int = 0
    average_revealed_fields: float | None = None


class ResultsDocument(BaseModel):
    """The committed D6 results JSON."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = "sentinel-eval/1"
    split: str
    seeds: SeedSpec
    personas: list[str]
    rules_version: str
    git_commit: str
    generated_at: str
    systems: dict[str, SystemResult]
    tamper: TamperResult
    fields_disclosed: FieldsDisclosed
    verification_time: VerificationTrials
    notes: list[str] = []


@dataclass
class SplitEvaluation:
    """In-memory evaluation result, before wrapping with run metadata."""

    personas: list[str]
    seeds: list[int]
    systems: dict[str, SystemResult]
    cases: dict[str, list[CaseResult]]
    tamper: TamperResult | None


def parse_seeds(spec: str) -> list[int]:
    """Parse '0-99', '0,2,5' or '7' into a list of non-negative seeds."""
    seeds: list[int] = []
    for part in spec.split(","):
        token = part.strip()
        if not token:
            raise ValueError(f"empty seed token in {spec!r}")
        if "-" in token:
            low_text, high_text = token.split("-", 1)
            low, high = int(low_text), int(high_text)
            if low < 0 or high < low:
                raise ValueError(f"invalid seed range {token!r}")
            seeds.extend(range(low, high + 1))
        else:
            value = int(token)
            if value < 0:
                raise ValueError(f"seed must be non-negative, got {value}")
            seeds.append(value)
    if not seeds:
        raise ValueError("no seeds given")
    return seeds


def context_from_batch(batch: dict[str, Any]) -> RuleContext:
    """Production feature extraction for one generated batch (no DB needed)."""
    parsed = LogBatch.model_validate(batch)
    features = compute_batch_features(parsed)
    events = tuple(
        RuleEvent(
            event_id=event.event_id,
            session_id=event.session_id,
            seq=event.seq,
            type=event.type,
            started_at=parse_ts(event.started_at),
            ended_at=parse_ts(event.ended_at),
            artifact_sha=event.artifact.sha256 if event.artifact else None,
            artifact_text=event.artifact.text if event.artifact else None,
            features=features[event.event_id],
        )
        for event in parsed.events
    )
    return RuleContext(events=events)


def baseline_count_only(completed_events: int) -> str:
    """B1: verify based only on the number of completed tasks."""
    return "verified" if completed_events >= B1_COUNT_THRESHOLD else "flagged"


def baseline_signature_only(
    batch: dict[str, Any],
    source_public_key: ec.EllipticCurvePublicKey,
    *,
    now: datetime,
) -> str:
    """B2: check only the log batch signature/hash-chain/timestamp/artifact integrity."""
    checks = verify_batch_integrity(batch, source_public_key, now=now)
    return "verified" if all(check.ok for check in checks) else "unverifiable"


def _system_result(
    cases: list[CaseResult], diagnostics: dict[str, int] | None = None
) -> SystemResult:
    overall, by_persona = summarize_cases(cases)
    return SystemResult(
        status="completed",
        overall=overall,
        by_persona=by_persona,
        diagnostics=diagnostics or {},
    )


def _empty_llm_diagnostics() -> dict[str, int]:
    diagnostics = {
        "llm_triggered": 0,
        "llm_used": 0,
        "llm_forced_review": 0,
        "llm_verdict_consistent": 0,
        "llm_verdict_inconsistent": 0,
        "llm_verdict_uncertain": 0,
        "human_approved": 0,
        "human_rejected": 0,
    }
    for reason in LLM_SKIP_REASONS:
        diagnostics[f"llm_skipped_{reason}"] = 0
    return diagnostics


def _record_llm_outcome(diagnostics: dict[str, int], outcome: LLMReviewOutcome) -> None:
    if outcome.triggered:
        diagnostics["llm_triggered"] += 1
    if outcome.used:
        diagnostics["llm_used"] += 1
        if outcome.verdict:
            diagnostics[f"llm_verdict_{outcome.verdict}"] += 1
        if outcome.forced_review:
            diagnostics["llm_forced_review"] += 1
    else:
        reason = outcome.skipped_reason or "model_error"
        key = f"llm_skipped_{reason}"
        if key not in diagnostics:
            diagnostics[key] = 0
        diagnostics[key] += 1


def _make_audit_session() -> tuple[Any, Session]:
    engine = create_db_engine(":memory:")
    init_db(engine)
    factory = make_session_factory(engine)
    return engine, factory()


def evaluate_split(
    *,
    personas: list[str] | None = None,
    seeds: list[int],
    include_llm: bool = False,
    settings: Settings | None = None,
    llm_client: Any | None = None,
    tamper: bool = True,
    tamper_records: int = 200,
    tamper_seed: int = 2026,
    now: datetime | None = None,
) -> SplitEvaluation:
    """Run B1/B2/A1 (and optional A2/Full with an LLM) over personas x seeds."""
    if not seeds:
        raise ValueError("at least one seed is required")
    active_personas = list(personas or ALL_PERSONAS)
    unknown = [persona for persona in active_personas if persona not in ALL_PERSONAS]
    if unknown:
        raise ValueError(f"unknown evaluation persona(s): {', '.join(unknown)}")
    active_settings = settings or Settings(_env_file=None, gemini_api_key="")
    if include_llm and llm_client is None and not active_settings.gemini_api_key:
        raise ValueError("include_llm needs GEMINI_API_KEY or an injected llm_client")
    current = now or EVAL_NOW
    signer = MockRingsSigner(ec.generate_private_key(ec.SECP256R1()))
    public_key = signer.public_key

    b1_cases: list[CaseResult] = []
    b2_cases: list[CaseResult] = []
    a1_cases: list[CaseResult] = []
    a2_cases: list[CaseResult] = []
    full_cases: list[CaseResult] = []
    diagnostics = _empty_llm_diagnostics()
    audit_engine: Any | None = None
    audit_session: Session | None = None
    if include_llm:
        audit_engine, audit_session = _make_audit_session()
    try:
        for persona in active_personas:
            label = label_for(persona)
            for seed in seeds:
                batch = generate_batch(persona, seed, signer)
                context = context_from_batch(batch)
                b1_status = baseline_count_only(len(context.completed_events))
                b2_status = baseline_signature_only(batch, public_key, now=current)
                results = run_rules(context)
                rule_findings: list[RuleFinding] = [
                    finding for result in results for finding in result.findings
                ]
                base_breakdown = score_findings(rule_findings)
                base_decision = route_status(
                    integrity_ok=True,
                    score_bp=base_breakdown.score_bp,
                    max_finding_bp=base_breakdown.max_finding_bp,
                    total_deduction_bp=base_breakdown.total_deduction_bp,
                )
                b1_cases.append(
                    CaseResult(persona=persona, seed=seed, label=label, status=b1_status)
                )
                b2_cases.append(
                    CaseResult(persona=persona, seed=seed, label=label, status=b2_status)
                )
                a1_cases.append(
                    CaseResult(
                        persona=persona,
                        seed=seed,
                        label=label,
                        status=base_decision.status,
                    )
                )
                if include_llm:
                    assert audit_session is not None
                    outcome = run_llm_review(
                        audit_session,
                        context=context,
                        findings=rule_findings,
                        score_bp=base_breakdown.score_bp,
                        routed_status=base_decision.status,
                        settings=active_settings,
                        validation_id=f"eval_{persona}_{seed}",
                        now=current,
                        client=llm_client,
                    )
                    _record_llm_outcome(diagnostics, outcome)
                    llm_findings = outcome.as_rule_findings()
                    all_findings = [*rule_findings, *llm_findings]
                    breakdown = score_findings(all_findings)
                    decision = route_status(
                        integrity_ok=True,
                        score_bp=breakdown.score_bp,
                        max_finding_bp=breakdown.max_finding_bp,
                        total_deduction_bp=breakdown.total_deduction_bp,
                        force_review=outcome.forced_review,
                    )
                    a2_cases.append(
                        CaseResult(
                            persona=persona,
                            seed=seed,
                            label=label,
                            status=decision.status,
                        )
                    )
                    if decision.status == "needs_review":
                        if label == "genuine":
                            diagnostics["human_approved"] += 1
                            full_status = "verified"
                        else:
                            diagnostics["human_rejected"] += 1
                            full_status = "flagged"
                    else:
                        full_status = decision.status
                    full_cases.append(
                        CaseResult(
                            persona=persona,
                            seed=seed,
                            label=label,
                            status=full_status,
                        )
                    )
    finally:
        if audit_session is not None:
            audit_session.close()
        if audit_engine is not None:
            audit_engine.dispose()

    systems: dict[str, SystemResult] = {
        "b1_count_only": _system_result(b1_cases),
        "b2_signature_only": _system_result(b2_cases),
        "a1_rules_only": _system_result(a1_cases),
    }
    cases: dict[str, list[CaseResult]] = {
        "b1_count_only": b1_cases,
        "b2_signature_only": b2_cases,
        "a1_rules_only": a1_cases,
    }
    if include_llm:
        systems["a2_rules_llm_no_humans"] = _system_result(a2_cases, diagnostics)
        systems["full_rules_llm_human"] = _system_result(full_cases, diagnostics)
        cases["a2_rules_llm_no_humans"] = a2_cases
        cases["full_rules_llm_human"] = full_cases
    else:
        reason = (
            "not run: pass --llm (and set GEMINI_API_KEY) to evaluate A2 and Full; "
            "no LLM calls were made for this split"
        )
        systems["a2_rules_llm_no_humans"] = SystemResult(status="not_run", reason=reason)
        systems["full_rules_llm_human"] = SystemResult(status="not_run", reason=reason)

    tamper_result = (
        run_tamper_harness(records=tamper_records, seed=tamper_seed, now=current)
        if tamper
        else None
    )
    return SplitEvaluation(
        personas=active_personas,
        seeds=list(seeds),
        systems=systems,
        cases=cases,
        tamper=tamper_result,
    )


def current_git_commit() -> str:
    """The git commit of the evaluated code (or 'unknown' outside git)."""
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return completed.stdout.strip() or "unknown"


def build_results_document(
    evaluation: SplitEvaluation,
    *,
    split: str,
    settings: Settings | None = None,
    git_commit: str | None = None,
    generated_at: str | None = None,
    trials: VerificationTrials | None = None,
) -> ResultsDocument:
    """Wrap a split evaluation into the JSON artifact committed for D6."""
    active_settings = settings or Settings(_env_file=None, gemini_api_key="")
    if len(evaluation.seeds) != len(set(evaluation.seeds)):
        raise ValueError("seeds must be unique")
    if evaluation.tamper is None:
        raise ValueError("tamper results are required for the committed document")
    tamper = evaluation.tamper
    fields_disclosed = FieldsDisclosed(
        measured=True,
        source=(
            "tamper harness presentations using the worker UI default field selection "
            f"({', '.join(['skills', 'stats', 'summary_en', 'limitations'])})"
        ),
        presentations=tamper.records,
        revealed_fields_total=tamper.fields_disclosed_total,
        average_revealed_fields=(
            tamper.fields_disclosed_total / tamper.records if tamper.records else None
        ),
    )
    verification_time = trials or VerificationTrials(
        measured=False,
        reason=(
            "not yet conducted: spec 14 needs 5+ people who have not seen the "
            "project, 3 records each; pass --trials with recorded timings"
        ),
    )
    notes = [
        "All data is synthetic; scores/statuses are decided by code.",
        "A1 = deterministic rules (R1-R8) + scoring/router, no LLM and no human.",
        "B1 count-only = verified when completed tasks >= 8, else flagged.",
        "B2 signature-only = log batch integrity checks only; every generated batch is valid.",
        "A2 = rules + live LLM Reviewer without humans (not run unless --llm).",
        "Full = A2 with a simulated perfect human resolving needs_review boxes "
        "by ground-truth persona label (approve genuine, reject gaming).",
        "Gaming detection positive class = gaming; detected = needs_review or flagged.",
        "Rates and Wilson 95% CIs are basis points (10000 = 100%).",
    ]
    return ResultsDocument(
        split=split,
        seeds=SeedSpec(
            first=min(evaluation.seeds),
            last=max(evaluation.seeds),
            per_persona=len(evaluation.seeds),
        ),
        personas=evaluation.personas,
        rules_version=active_settings.rules_version,
        git_commit=git_commit if git_commit is not None else current_git_commit(),
        generated_at=generated_at or utc_now_iso(),
        systems=evaluation.systems,
        tamper=tamper,
        fields_disclosed=fields_disclosed,
        verification_time=verification_time,
        notes=notes,
    )


def _load_trials(path: Path) -> VerificationTrials:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("trials file must be a JSON list of per-participant timing lists")
    return summarize_trials(raw)


def _print_summary(document: ResultsDocument, out: str) -> None:
    print(f"split={document.split} seeds={document.seeds.first}-{document.seeds.last} "
          f"({document.seeds.per_persona} per persona) commit={document.git_commit[:12]} "
          f"rules_version={document.rules_version}")
    for name in SYSTEM_NAMES:
        system = document.systems.get(name)
        if system is None:
            continue
        if system.status != "completed" or system.overall is None:
            print(f"  {name}: {system.status} ({system.reason})")
            continue
        m = system.overall
        print(
            f"  {name}: accuracy={m.validation_accuracy_bp} fpr={m.false_positive_rate_bp} "
            f"review={m.review_rate_bp} miss={m.gaming_miss_rate_bp} "
            f"precision={m.gaming_detection_precision_bp} recall={m.gaming_detection_recall_bp}"
        )
    print(
        f"  tamper: rejected={document.tamper.rejected}/{document.tamper.records} "
        f"baseline_valid={document.tamper.baseline_valid} target_met={document.tamper.target_met}"
    )
    print(f"  wrote {out}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m sentinel.eval.run_eval",
        description="Sentinel D6 evaluation harness (synthetic personas, frozen test split).",
    )
    parser.add_argument("--split", choices=sorted(SPLIT_SEEDS), default="dev")
    parser.add_argument(
        "--seeds",
        default=None,
        help="override seed list/range; defaults to 0-99 (dev) or 1000-1299 (test)",
    )
    parser.add_argument(
        "--personas",
        default=None,
        help="comma-separated subset of personas (default: all six)",
    )
    parser.add_argument(
        "--llm",
        action="store_true",
        help="also run A2/Full with the configured Gemini reviewer (network calls)",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="output JSON path (default: sentinel/eval/results/<split>.json; '-' for stdout)",
    )
    parser.add_argument(
        "--trials",
        default=None,
        help="optional JSON file with per-participant timed verification trials",
    )
    parser.add_argument("--tamper-records", type=int, default=200)
    args = parser.parse_args(argv)

    if args.seeds:
        try:
            seeds = parse_seeds(args.seeds)
        except ValueError as exc:
            parser.error(str(exc))
    else:
        seeds = list(SPLIT_SEEDS[args.split])

    personas = ALL_PERSONAS
    if args.personas:
        personas = tuple(part.strip() for part in args.personas.split(",") if part.strip())
        unknown = [persona for persona in personas if persona not in ALL_PERSONAS]
        if unknown:
            parser.error(f"unknown persona(s): {', '.join(unknown)}")

    settings = get_settings()
    if args.llm and not settings.gemini_api_key:
        print("error: --llm needs GEMINI_API_KEY in the environment or .env", file=sys.stderr)
        return 1
    if not args.llm:
        # Keep deterministic evaluation paths off the network even if a key exists.
        settings = settings.model_copy(update={"gemini_api_key": ""})
    trials = None
    if args.trials:
        try:
            trials = _load_trials(Path(args.trials))
        except (OSError, ValueError) as exc:
            print(f"error: could not read trials: {exc}", file=sys.stderr)
            return 1

    evaluation = evaluate_split(
        personas=list(personas),
        seeds=seeds,
        include_llm=args.llm,
        settings=settings,
        tamper=True,
        tamper_records=args.tamper_records,
    )
    document = build_results_document(
        evaluation,
        split=args.split,
        settings=settings,
        trials=trials,
    )
    payload = document.model_dump_json(indent=2) + "\n"
    if args.out == "-":
        print(payload, end="")
        return 0
    out_path = Path(args.out) if args.out else Path("sentinel/eval/results") / f"{args.split}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(payload, encoding="utf-8")
    _print_summary(document, str(out_path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
