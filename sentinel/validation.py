"""Deterministic validation pipeline: features -> rules R1-R8 -> score -> route.

Scope rule: the pipeline reads only events of sessions listed in the worker's
consent, and only from verified log batches (unverifiable batches never store
events). Nothing outside `consent.session_ids` reaches the rules or the
stored validation result.

D5 wraps this same deterministic path with the Evidence Agent and the LLM
Reviewer; this module stays the fallback and the place where score and status
are computed by code.
"""

from __future__ import annotations

import secrets
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from sentinel.agent import run_evidence_agent
from sentinel.config import Settings, get_settings
from sentinel.consent import consent_inactive_reason
from sentinel.db import utc_now_iso, write_audit
from sentinel.features import ensure_event_features, format_ts
from sentinel.llm_review import LLMReviewOutcome, run_llm_review
from sentinel.models import Consent, Event, Finding, ReviewItem, Validation
from sentinel.models import LogBatch as LogBatchRow
from sentinel.orchestrator import OrchestratorState, record_state
from sentinel.router import RouterDecision, route_status
from sentinel.rules import RULE_TITLES, RuleContext, RuleEvent, RuleFinding, run_rules
from sentinel.scoring import ScoreBreakdown, score_findings
from sentinel.tools import ToolBox

ARTIFACT_EXCERPT_CHARS = 500


class ValidationRequestError(ValueError):
    """Validation could not start; `code` is the stable API error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class _TimelineEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str
    seq: int
    type: str
    started_at: str
    ended_at: str
    duration_s: int
    difficulty: int
    skill_tags: list[str]
    completed: bool
    success: bool | None
    actions: int | None
    gap_cv_milli: int | None
    artifact_chars: int


class _ValidationSession(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str
    start: str
    end: str
    span_s: int
    events_count: int
    completed: int
    success: int
    success_bp: int
    idle_s: int
    idle_share_bp: int
    overlap_s: int
    overlap_share_bp: int
    d1: int
    d1_share_bp: int
    work_s: int
    max_difficulty: int
    artifacts: int
    skills: list[str]
    events: list[_TimelineEvent]


class _RuleSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule_id: str
    title: str
    triggered: bool
    weight_bp: int
    metrics: dict[str, int]


class _ArtifactExcerpt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str
    artifact_sha: str | None
    text: str
    truncated: bool


def _timeline_event(event: RuleEvent) -> _TimelineEvent:
    return _TimelineEvent(
        event_id=event.event_id,
        seq=event.seq,
        type=event.type,
        started_at=format_ts(event.started_at),
        ended_at=format_ts(event.ended_at),
        duration_s=event.duration_s,
        difficulty=event.difficulty,
        skill_tags=event.features.skill_tags,
        completed=event.completed,
        success=event.features.success,
        actions=event.features.actions,
        gap_cv_milli=event.features.gap_cv_milli,
        artifact_chars=event.features.artifact_chars,
    )


def _sessions_payload(context: RuleContext) -> list[dict[str, Any]]:
    sessions: list[dict[str, Any]] = []
    for events in context.sessions().values():
        features = events[0].features.session
        sessions.append(
            _ValidationSession(
                session_id=features.session_id,
                start=features.start,
                end=features.end,
                span_s=features.span_s,
                events_count=features.events,
                completed=features.completed,
                success=features.success,
                success_bp=features.success_bp,
                idle_s=features.idle_s,
                idle_share_bp=features.idle_share_bp,
                overlap_s=features.overlap_s,
                overlap_share_bp=features.overlap_share_bp,
                d1=features.d1,
                d1_share_bp=features.d1_share_bp,
                work_s=features.work_s,
                max_difficulty=features.max_difficulty,
                artifacts=features.artifacts,
                skills=features.skills,
                events=[_timeline_event(event) for event in events],
            ).model_dump(mode="json")
        )
    return sessions


def _rules_payload(results: Sequence[Any]) -> list[dict[str, Any]]:
    summaries: list[dict[str, Any]] = []
    for result in results:
        summaries.append(
            _RuleSummary(
                rule_id=result.rule_id,
                title=RULE_TITLES[result.rule_id],
                triggered=result.triggered,
                weight_bp=max((finding.weight_bp for finding in result.findings), default=0),
                metrics=result.metrics,
            ).model_dump(mode="json")
        )
    return summaries


def _excerpts_payload(
    context: RuleContext, findings: Sequence[RuleFinding]
) -> list[dict[str, Any]]:
    """First 500 characters of every artifact cited by a finding (untrusted data)."""
    cited = {ref for finding in findings for ref in finding.evidence_refs}
    excerpts: list[dict[str, Any]] = []
    for event in context.artifact_events:
        if event.event_id not in cited or event.artifact_text is None:
            continue
        text = event.artifact_text
        excerpts.append(
            _ArtifactExcerpt(
                event_id=event.event_id,
                artifact_sha=event.artifact_sha,
                text=text[:ARTIFACT_EXCERPT_CHARS],
                truncated=len(text) > ARTIFACT_EXCERPT_CHARS,
            ).model_dump(mode="json")
        )
    return excerpts


def events_for_consent(session: Session, consent: Consent) -> list[Event]:
    """Verified events of the consented sessions (nothing outside the consent)."""
    batch_ids = list(
        session.scalars(
            select(LogBatchRow.id).where(
                LogBatchRow.user_id == consent.user_id,
                LogBatchRow.verified.is_(True),
            )
        ).all()
    )
    if not batch_ids:
        return []
    ensure_event_features(session, batch_ids)
    rows = list(
        session.scalars(
            select(Event)
            .join(LogBatchRow, Event.batch_id == LogBatchRow.id)
            .where(
                LogBatchRow.user_id == consent.user_id,
                LogBatchRow.verified.is_(True),
                Event.session_id.in_(consent.session_ids),
            )
        ).all()
    )
    return sorted(rows, key=lambda row: (row.started_at, row.seq, row.id))


def findings_for_validation(session: Session, validation_id: str) -> list[RuleFinding]:
    """Stored findings of one validation, in insertion order."""
    rows = session.scalars(
        select(Finding).where(Finding.validation_id == validation_id).order_by(Finding.id)
    ).all()
    return [
        RuleFinding(
            rule_id=row.rule_id,
            severity=row.severity,  # type: ignore[arg-type]
            weight_bp=row.weight_bp,
            explanation=row.explanation,
            evidence_refs=list(row.evidence_refs),
        )
        for row in rows
    ]


def run_validation(
    session: Session,
    consent_id: str,
    *,
    rules_version: str | None = None,
    now: datetime | None = None,
    settings: Settings | None = None,
    llm_client: Any | None = None,
    agent_client: Any | None = None,
) -> Validation:
    """Validate one consent end to end and store the result. Caller owns the transaction.

    The code runs all rules, wraps them with the Evidence Agent and LLM
    Reviewer, then recomputes score and status from every finding. Tests and
    offline runs inject fake clients or use the deterministic fallback; no
    network call happens without an injected client or `GEMINI_API_KEY`.

    Raises ValidationRequestError with code `consent_not_found`,
    `consent_inactive` or `no_events`.
    """
    consent = session.get(Consent, consent_id)
    if consent is None:
        raise ValidationRequestError("consent_not_found", f"consent {consent_id!r} does not exist")
    current = now if now is not None else datetime.now(UTC)
    if current.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    inactive = consent_inactive_reason(consent, now=current)
    if inactive is not None:
        raise ValidationRequestError("consent_inactive", inactive)

    rows = events_for_consent(session, consent)
    if not rows:
        raise ValidationRequestError(
            "no_events", f"consent {consent_id} covers no verified events"
        )
    active_settings = settings or get_settings()
    context = RuleContext.from_rows(rows)
    rule_results = run_rules(context)
    rule_findings = [finding for result in rule_results for finding in result.findings]
    initial_breakdown: ScoreBreakdown = score_findings(rule_findings)
    # Only verified batches store events, so integrity is known to hold here.
    initial_decision: RouterDecision = route_status(
        integrity_ok=True,
        score_bp=initial_breakdown.score_bp,
        max_finding_bp=initial_breakdown.max_finding_bp,
        total_deduction_bp=initial_breakdown.total_deduction_bp,
    )

    timestamp = utc_now_iso(current)
    version = rules_version or active_settings.rules_version
    validation_id = "v_" + secrets.token_hex(6)
    record_state(
        session,
        actor="orchestrator",
        state=OrchestratorState.CHECKING,
        ref=validation_id,
        detail={
            "consent_id": consent.id,
            "user_id": consent.user_id,
            "rules_version": version,
            "sessions": len(context.sessions()),
        },
        ts=timestamp,
    )

    llm_state: dict[str, LLMReviewOutcome | None] = {"outcome": None}

    def ensure_llm_review(session_ids: list[str] | None = None) -> dict[str, Any]:
        outcome = llm_state["outcome"]
        if outcome is None:
            outcome = run_llm_review(
                session,
                context=context,
                findings=rule_findings,
                score_bp=initial_breakdown.score_bp,
                routed_status=initial_decision.status,
                settings=active_settings,
                validation_id=validation_id,
                now=current,
                client=llm_client,
                session_ids=session_ids,
            )
            llm_state["outcome"] = outcome
        return outcome.tool_payload()

    toolbox = ToolBox(
        consent=consent,
        context=context,
        rule_results=rule_results,
        max_calls=active_settings.agent_max_calls,
        llm_callback=ensure_llm_review,
    )
    agent_run = run_evidence_agent(
        toolbox,
        settings=active_settings,
        rule_results=rule_results,
        client=agent_client,
    )
    outcome = llm_state["outcome"]
    if outcome is None:
        ensure_llm_review(None)
        outcome = llm_state["outcome"]
    if outcome is None:  # pragma: no cover - ensure_llm_review always sets it
        outcome = LLMReviewOutcome(triggered=False, used=False, skipped_reason="not_triggered")

    llm_findings = outcome.as_rule_findings()
    all_findings = [*rule_findings, *llm_findings]
    breakdown: ScoreBreakdown = score_findings(all_findings)
    decision: RouterDecision = route_status(
        integrity_ok=True,
        score_bp=breakdown.score_bp,
        max_finding_bp=breakdown.max_finding_bp,
        total_deduction_bp=breakdown.total_deduction_bp,
        force_review=outcome.forced_review,
    )

    result_payload: dict[str, Any] = {
        "routed_status": decision.status,
        "route_reasons": decision.reasons,
        "score": breakdown.model_dump(mode="json"),
        "rules_version": version,
        "reviewed": False,
        "review": None,
        "sessions": _sessions_payload(context),
        "rules": _rules_payload(rule_results),
        "artifact_excerpts": _excerpts_payload(context, all_findings),
        "llm": outcome.result_payload(),
        "llm_skipped": None if outcome.used else outcome.skipped_reason,
        "agent_log": [entry.model_dump(mode="json") for entry in agent_run.log],
        "agent": agent_run.metadata(),
    }
    validation = Validation(
        id=validation_id,
        consent_id=consent.id,
        status=decision.status,
        score_bp=breakdown.score_bp,
        rules_version=version,
        llm_used=outcome.used,
        result=result_payload,
        created_at=timestamp,
    )
    session.add(validation)
    session.flush()

    for finding in all_findings:
        session.add(
            Finding(
                validation_id=validation.id,
                rule_id=finding.rule_id,
                severity=finding.severity,
                weight_bp=finding.weight_bp,
                explanation=finding.explanation,
                evidence_refs=finding.evidence_refs,
            )
        )

    review_item_id: str | None = None
    if decision.status == "needs_review":
        review_item_id = "ri_" + secrets.token_hex(6)
        session.add(
            ReviewItem(
                id=review_item_id,
                validation_id=validation.id,
                state="pending",
                reviewer=None,
                decision=None,
                note=None,
                decided_at=None,
            )
        )
        write_audit(
            session,
            actor="router",
            action="review.queued",
            ref=review_item_id,
            detail={
                "validation_id": validation.id,
                "status": decision.status,
                "score_bp": breakdown.score_bp,
            },
            ts=timestamp,
        )

    route_state = {
        "verified": OrchestratorState.VERIFIED,
        "needs_review": OrchestratorState.NEEDS_REVIEW,
        "flagged": OrchestratorState.FLAGGED,
        "unverifiable": OrchestratorState.UNVERIFIABLE,
    }[decision.status]
    record_state(
        session,
        actor="validator",
        state=route_state,
        ref=validation.id,
        detail={
            "consent_id": consent.id,
            "user_id": consent.user_id,
            "status": decision.status,
            "score_bp": breakdown.score_bp,
            "rules_version": version,
            "findings": [
                {"rule_id": finding.rule_id, "weight_bp": finding.weight_bp}
                for finding in all_findings
            ],
            "review_item_id": review_item_id,
        },
        ts=timestamp,
    )
    session.flush()
    return validation
