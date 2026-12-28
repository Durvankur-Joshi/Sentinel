"""Evidence Agent tools: read-only and scoped to one consent (spec 6.2).

The consent check lives in this wrapper, not in the agent prompt: every
session or event argument is looked up in the context built from the
consented events, so an unconsented id returns a stable error instead of
data. The wrapper also enforces `AGENT_MAX_CALLS` and records a compact log
entry (name, args, result size) for every call; the wallet UI shows that log
as "What the agent did".

Nothing here computes or changes a score or a status. `finalize` only stores
`status_hint` and `notes` as untrusted advice; the router recomputes the
decision from findings in `validation.py`.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from sentinel.models import Consent
from sentinel.rules import RULES, RuleContext, RuleResult
from sentinel.rules.r6_copied import jaccard_bp, shingles


class ToolError(ValueError):
    """A tool call was refused; `code` is a stable machine-readable reason."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class ToolBudgetExceeded(ToolError):
    """The agent tried to make more tool calls than `AGENT_MAX_CALLS`."""

    def __init__(self, max_calls: int) -> None:
        super().__init__(
            "budget_exceeded",
            f"tool-call budget of {max_calls} calls is exhausted",
        )
        self.max_calls = max_calls


class AgentLogEntry(BaseModel):
    """One persisted tool call: name, args, result size and where it came from."""

    model_config = ConfigDict(extra="forbid")

    name: str
    args: dict[str, Any]
    result_size: int = Field(ge=0)
    phase: Literal["agent", "fallback"] = "agent"
    error: str | None = None


def result_size(result: Any) -> int:
    """Compact JSON character length of a tool result (integers only, no floats)."""
    text = json.dumps(result, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return len(text)


class ToolBox:
    """Read-only tool dispatch for one consent, with consent check and budget."""

    def __init__(
        self,
        *,
        consent: Consent,
        context: RuleContext,
        rule_results: list[RuleResult],
        max_calls: int,
        llm_callback: Callable[[list[str]], dict[str, Any]] | None = None,
    ) -> None:
        if max_calls < 0:
            raise ValueError("max_calls cannot be negative")
        self.consent = consent
        self.context = context
        self.rule_results = {result.rule_id: result for result in rule_results}
        self.max_calls = max_calls
        self.llm_callback = llm_callback
        self._consented = set(consent.session_ids)
        self.sessions = context.sessions()
        self.events_by_id = {
            event.event_id: event
            for event in context.events
            if event.session_id in self._consented
        }
        self._session_event_ids = {
            session_id: {event.event_id for event in events}
            for session_id, events in self.sessions.items()
        }
        self.log: list[AgentLogEntry] = []
        self.agent_calls = 0
        self.status_hint: str | None = None
        self.notes: str | None = None
        self._llm_result: dict[str, Any] | None = None

    # ------------------------------------------------------------- consent checks

    def _require_session(self, session_id: Any) -> str:
        if not isinstance(session_id, str) or not session_id:
            raise ToolError("invalid_args", "session_id must be a non-empty string")
        if session_id not in self._consented:
            raise ToolError(
                "session_not_consented",
                f"session {session_id!r} is outside this consent and cannot be read",
            )
        if session_id not in self.sessions:
            raise ToolError("session_not_found", f"session {session_id!r} has no consented events")
        return session_id

    def _require_event(self, event_id: Any) -> str:
        if not isinstance(event_id, str) or not event_id:
            raise ToolError("invalid_args", "event id must be a non-empty string")
        if event_id not in self.events_by_id:
            raise ToolError(
                "event_not_consented",
                f"event {event_id!r} is not in a consented session",
            )
        return event_id

    # -------------------------------------------------------------------- tools

    def _list_consented_sessions(self) -> dict[str, Any]:
        sessions: list[dict[str, Any]] = []
        for session_id, events in self.sessions.items():
            if session_id not in self._consented:
                continue
            features = events[0].features.session
            sessions.append(
                {
                    "session_id": features.session_id,
                    "start": features.start,
                    "end": features.end,
                    "span_s": features.span_s,
                    "events": features.events,
                    "completed": features.completed,
                    "success_bp": features.success_bp,
                    "max_difficulty": features.max_difficulty,
                    "skills": list(features.skills),
                }
            )
        return {"consent_id": self.consent.id, "sessions": sessions}

    def _get_session_features(self, args: dict[str, Any]) -> dict[str, Any]:
        session_id = self._require_session(args.get("session_id"))
        events = self.sessions[session_id]
        features = events[0].features.session
        return {
            "session_id": session_id,
            "session": {
                "start": features.start,
                "end": features.end,
                "span_s": features.span_s,
                "events": features.events,
                "completed": features.completed,
                "success": features.success,
                "success_bp": features.success_bp,
                "idle_s": features.idle_s,
                "idle_share_bp": features.idle_share_bp,
                "overlap_s": features.overlap_s,
                "overlap_share_bp": features.overlap_share_bp,
                "d1": features.d1,
                "d1_share_bp": features.d1_share_bp,
                "work_s": features.work_s,
                "max_difficulty": features.max_difficulty,
                "artifacts": features.artifacts,
                "skills": list(features.skills),
            },
            "events": [
                {
                    "event_id": event.event_id,
                    "seq": event.seq,
                    "type": event.type,
                    "started_at": event.started_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "ended_at": event.ended_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "duration_s": event.duration_s,
                    "difficulty": event.difficulty,
                    "skill_tags": list(event.features.skill_tags),
                    "completed": event.features.completed,
                    "success": event.features.success,
                    "actions": event.features.actions,
                    "gap_cv_milli": event.features.gap_cv_milli,
                    "artifact_chars": event.features.artifact_chars,
                }
                for event in events
            ],
        }

    def _run_rule(self, args: dict[str, Any]) -> dict[str, Any]:
        rule_id = args.get("rule_id")
        if not isinstance(rule_id, str) or rule_id not in RULES:
            raise ToolError("unknown_rule", f"unknown rule id {rule_id!r}")
        session_id = self._require_session(args.get("session_id"))
        result = self.rule_results[rule_id]
        event_ids = self._session_event_ids[session_id]
        findings = [
            finding.model_dump(mode="json")
            for finding in result.findings
            if set(finding.evidence_refs) & event_ids
        ]
        return {
            "rule_id": rule_id,
            "title": RULES[rule_id].title,
            "session_id": session_id,
            "triggered": bool(findings),
            "findings": findings,
            "metrics": result.metrics,
        }

    def _compare_artifacts(self, args: dict[str, Any]) -> dict[str, Any]:
        event_a_id = self._require_event(args.get("event_a"))
        event_b_id = self._require_event(args.get("event_b"))
        event_a = self.events_by_id[event_a_id]
        event_b = self.events_by_id[event_b_id]
        left = shingles(event_a.artifact_text) if event_a.artifact_text else frozenset()
        right = shingles(event_b.artifact_text) if event_b.artifact_text else frozenset()
        shared = len(left & right)
        return {
            "event_a": event_a_id,
            "event_b": event_b_id,
            "artifact_sha_a": event_a.artifact_sha,
            "artifact_sha_b": event_b.artifact_sha,
            "shingle_count_a": len(left),
            "shingle_count_b": len(right),
            "shared_shingles": shared,
            "jaccard_bp": jaccard_bp(left, right),
        }

    def _request_llm_review(self, args: dict[str, Any]) -> dict[str, Any]:
        session_ids = args.get("session_ids")
        if not isinstance(session_ids, list) or not session_ids:
            raise ToolError("invalid_args", "session_ids must be a non-empty list")
        checked = [self._require_session(session_id) for session_id in session_ids]
        if self._llm_result is not None:
            return self._llm_result
        if self.llm_callback is None:
            result: dict[str, Any] = {
                "used": False,
                "skipped_reason": "llm_not_configured",
                "findings": [],
            }
        else:
            result = self.llm_callback(checked)
        self._llm_result = result
        return result

    def _finalize(self, args: dict[str, Any]) -> dict[str, Any]:
        status_hint = args.get("status_hint")
        notes = args.get("notes")
        if not isinstance(status_hint, str) or not status_hint.strip():
            raise ToolError("invalid_args", "status_hint must be a non-empty string")
        if len(status_hint) > 64:
            raise ToolError("invalid_args", "status_hint must be at most 64 characters")
        if not isinstance(notes, str):
            raise ToolError("invalid_args", "notes must be a string")
        if len(notes) > 2000:
            raise ToolError("invalid_args", "notes must be at most 2000 characters")
        self.status_hint = status_hint.strip()
        self.notes = notes
        return {
            "status_hint": self.status_hint,
            "notes": self.notes,
            "trusted": False,
            "message": "recorded as advice only; code recomputes score and status",
        }

    # ------------------------------------------------------------------- wrapper

    def dispatch(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Run one tool after checking arguments; raises ToolError on refusal."""
        if not isinstance(args, dict):
            raise ToolError("invalid_args", "tool arguments must be an object")
        if name == "list_consented_sessions":
            if args:
                raise ToolError("invalid_args", "list_consented_sessions takes no arguments")
            return self._list_consented_sessions()
        if name == "get_session_features":
            return self._get_session_features(args)
        if name == "run_rule":
            return self._run_rule(args)
        if name == "compare_artifacts":
            return self._compare_artifacts(args)
        if name == "request_llm_review":
            return self._request_llm_review(args)
        if name == "finalize":
            return self._finalize(args)
        raise ToolError("unknown_tool", f"unknown tool {name!r}")

    def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Budgeted public entry point: enforces max calls and persists the log."""
        if self.agent_calls >= self.max_calls:
            raise ToolBudgetExceeded(self.max_calls)
        self.agent_calls += 1
        error_code: str | None = None
        try:
            result = self.dispatch(name, args)
        except ToolError as exc:
            error_code = exc.code
            result = {"error": {"code": exc.code, "message": str(exc)}}
        self.log.append(
            AgentLogEntry(
                name=name,
                args=dict(args) if isinstance(args, dict) else {},
                result_size=result_size(result),
                phase="agent",
                error=error_code,
            )
        )
        return result

    def log_fallback(
        self, name: str, args: dict[str, Any], result: Any
    ) -> AgentLogEntry:
        """Record one deterministic-fallback step (outside the agent call budget)."""
        entry = AgentLogEntry(
            name=name,
            args=dict(args),
            result_size=result_size(result),
            phase="fallback",
            error=None,
        )
        self.log.append(entry)
        return entry


__all__ = [
    "AgentLogEntry",
    "ToolBox",
    "ToolBudgetExceeded",
    "ToolError",
    "result_size",
]
