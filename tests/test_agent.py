"""Evidence Agent and tool-wrapper tests (spec 6.2): consent, budget, fallback, finalize."""

from __future__ import annotations

from sentinel.agent import (
    AGENT_SYSTEM_PROMPT,
    fallback_all_rules,
    run_evidence_agent,
    tool_declarations,
)
from sentinel.config import Settings
from sentinel.models import Consent
from sentinel.orchestrator import OrchestratorState
from sentinel.rules import RULES, r8_claims, run_rules
from sentinel.tools import ToolBox, ToolBudgetExceeded, ToolError
from tests.fakes import AgentResponse, FakeClient, FakeFunctionCall
from tests.helpers import build_context, ev, t

TEXT_A = "alpha bravo charlie delta echo foxtrot golf hotel"
TEXT_B = "india juliet kilo lima mike november oscar papa"


def _context():
    return build_context(
        [
            ev(
                "s_a",
                "task_completed",
                t("09:00:00"),
                t("09:10:00"),
                difficulty=1,
                success=True,
                skill_tags=["python"],
                artifact=TEXT_A,
            ),
            ev(
                "s_a",
                "task_completed",
                t("10:00:00"),
                t("10:10:00"),
                difficulty=1,
                success=True,
                skill_tags=["python"],
                artifact=TEXT_B,
            ),
            ev(
                "s_b",
                "task_completed",
                t("11:00:00"),
                t("11:10:00"),
                difficulty=1,
                success=True,
                skill_tags=["python"],
                artifact=TEXT_A + " india",
            ),
        ]
    )


def _toolbox(
    *,
    session_ids: list[str] | None = None,
    max_calls: int = 20,
    llm_callback=None,
) -> ToolBox:
    context = _context()
    rule_results = run_rules(context)
    consent = Consent(
        id="c_partial",
        user_id="u_demo_test",
        session_ids=session_ids if session_ids is not None else ["s_a"],
        purpose="evidence test",
        created_at="2026-12-26T10:00:00Z",
        expires_at="2027-01-02T10:00:00Z",
        revoked=False,
    )
    return ToolBox(
        consent=consent,
        context=context,
        rule_results=rule_results,
        max_calls=max_calls,
        llm_callback=llm_callback,
    )


def test_tool_wrapper_enforces_consent_on_every_tool() -> None:
    llm_calls: list[list[str]] = []

    def callback(session_ids: list[str]):
        llm_calls.append(session_ids)
        return {"used": True, "verdict": "consistent", "confidence_bp": 9000, "findings": []}

    toolbox = _toolbox(session_ids=["s_a"], llm_callback=callback)
    listed = toolbox.call("list_consented_sessions", {})
    assert listed["consent_id"] == "c_partial"
    assert [session["session_id"] for session in listed["sessions"]] == ["s_a"]

    refused = [
        ("get_session_features", {"session_id": "s_b"}),
        ("run_rule", {"rule_id": "R8", "session_id": "s_b"}),
        ("compare_artifacts", {"event_a": "e_000001", "event_b": "e_000003"}),
        ("request_llm_review", {"session_ids": ["s_b"]}),
    ]
    for name, args in refused:
        result = toolbox.call(name, args)
        assert "error" in result, (name, result)
        assert result["error"]["code"] in {
            "session_not_consented",
            "event_not_consented",
        }, (name, result)
    assert llm_calls == []
    assert [entry.error for entry in toolbox.log[1:]] == [
        "session_not_consented",
        "session_not_consented",
        "event_not_consented",
        "session_not_consented",
    ]
    assert all(entry.phase == "agent" for entry in toolbox.log)
    assert all(entry.result_size >= 0 for entry in toolbox.log)

    # The dispatch entry point raises the same typed refusal.
    try:
        toolbox.dispatch("get_session_features", {"session_id": "s_b"})
    except ToolError as exc:
        assert exc.code == "session_not_consented"
    else:  # pragma: no cover
        raise AssertionError("unconsented session was not refused")


def test_tools_return_read_only_numbers_and_finalize_is_advice_only() -> None:
    llm_calls: list[list[str]] = []

    def callback(session_ids: list[str]):
        llm_calls.append(session_ids)
        return {"used": True, "verdict": "consistent", "confidence_bp": 9000, "findings": []}

    toolbox = _toolbox(session_ids=["s_a", "s_b"], llm_callback=callback)
    features = toolbox.call("get_session_features", {"session_id": "s_a"})
    assert features["session_id"] == "s_a"
    assert len(features["events"]) == 2
    assert features["session"]["events"] == 2
    assert features["session"]["max_difficulty"] == 1

    rule_out = toolbox.call("run_rule", {"rule_id": "R8", "session_id": "s_a"})
    assert rule_out["rule_id"] == "R8"
    assert rule_out["session_id"] == "s_a"
    assert rule_out["title"]
    assert isinstance(rule_out["metrics"], dict)

    compared = toolbox.call(
        "compare_artifacts", {"event_a": "e_000001", "event_b": "e_000003"}
    )
    assert compared["shingle_count_a"] == 4
    assert compared["shingle_count_b"] == 5
    assert compared["shared_shingles"] == 4
    assert compared["jaccard_bp"] == 8000
    numeric_keys = {
        "shingle_count_a",
        "shingle_count_b",
        "shared_shingles",
        "jaccard_bp",
    }
    assert all(isinstance(compared[key], int) for key in numeric_keys)

    first = toolbox.call("request_llm_review", {"session_ids": ["s_a", "s_b"]})
    second = toolbox.call("request_llm_review", {"session_ids": ["s_a"]})
    assert first == second
    assert first["used"] is True
    assert len(llm_calls) == 1  # reviewer result is cached per run

    finalized = toolbox.call(
        "finalize", {"status_hint": "verified", "notes": "looks good to me"}
    )
    assert finalized["trusted"] is False
    assert toolbox.status_hint == "verified"
    assert toolbox.notes == "looks good to me"

    bad = toolbox.call("finalize", {"status_hint": "", "notes": "x"})
    assert bad["error"]["code"] == "invalid_args"
    unknown = toolbox.call("run_rule", {"rule_id": "R99", "session_id": "s_a"})
    assert unknown["error"]["code"] == "unknown_rule"
    unknown_tool = toolbox.call("delete_everything", {})
    assert unknown_tool["error"]["code"] == "unknown_tool"


def test_tool_budget_is_enforced_by_the_wrapper() -> None:
    toolbox = _toolbox(session_ids=["s_a"], max_calls=2)
    toolbox.call("list_consented_sessions", {})
    toolbox.call("get_session_features", {"session_id": "s_a"})
    assert toolbox.agent_calls == 2
    try:
        toolbox.call("list_consented_sessions", {})
    except ToolBudgetExceeded as exc:
        assert exc.code == "budget_exceeded"
        assert exc.max_calls == 2
    else:  # pragma: no cover
        raise AssertionError("budget was not enforced")
    assert len(toolbox.log) == 2
    assert toolbox.agent_calls == 2


def test_manual_gemini_loop_calls_tools_and_finalizes() -> None:
    settings = Settings(_env_file=None, agent_max_calls=8, gemini_api_key="")
    calls = [
        AgentResponse([FakeFunctionCall("list_consented_sessions", {})]),
        AgentResponse([FakeFunctionCall("run_rule", {"rule_id": "R8", "session_id": "s_a"})]),
        AgentResponse(
            [FakeFunctionCall("finalize", {"status_hint": "verified", "notes": "done"})]
        ),
    ]
    client = FakeClient(responses=calls)
    toolbox = _toolbox(session_ids=["s_a"])
    run = run_evidence_agent(
        toolbox, settings=settings, rule_results=run_rules(_context()), client=client
    )

    assert run.mode == "gemini"
    assert run.fallback_used is False
    assert run.model == settings.sentinel_model
    assert run.status_hint == "verified"
    assert run.notes == "done"
    assert run.agent_calls == 3
    assert [entry.name for entry in run.log] == [
        "list_consented_sessions",
        "run_rule",
        "finalize",
    ]
    assert run.log[1].args == {"rule_id": "R8", "session_id": "s_a"}
    assert all(entry.phase == "agent" and entry.error is None for entry in run.log)

    assert len(client.models.calls) == 3
    first_config = client.models.calls[0]["config"]
    assert first_config.system_instruction == AGENT_SYSTEM_PROMPT
    assert first_config.temperature == 0
    assert first_config.automatic_function_calling.disable is True
    declarations = first_config.tools[0].function_declarations
    assert [decl.name for decl in declarations] == [
        "list_consented_sessions",
        "get_session_features",
        "run_rule",
        "compare_artifacts",
        "request_llm_review",
        "finalize",
    ]
    assert len(tool_declarations()) == 6
    assert set(RULES) >= {"R8"}
    # After the first tool call, the next request carries the tool response.
    followup_contents = client.models.calls[1]["contents"]
    assert len(followup_contents) >= 3
    function_parts = [
        part
        for content in followup_contents
        for part in (content.parts or [])
        if part.function_response is not None
    ]
    assert function_parts[0].function_response.name == "list_consented_sessions"
    assert "result" in function_parts[0].function_response.response


def test_model_fallback_and_no_tool_call_fallback_are_deterministic() -> None:
    settings = Settings(
        _env_file=None,
        agent_max_calls=8,
        sentinel_model="primary-model",
        sentinel_model_fallback="backup-model",
    )

    def handler(model: str, _contents, _config):
        if model == "primary-model":
            raise RuntimeError("primary unavailable")
        return AgentResponse(
            [FakeFunctionCall("finalize", {"status_hint": "fallback", "notes": "ok"})]
        )

    client = FakeClient(handler=handler)
    toolbox = _toolbox(session_ids=["s_a"])
    run = run_evidence_agent(
        toolbox, settings=settings, rule_results=run_rules(_context()), client=client
    )
    assert run.mode == "gemini"
    assert run.model == "backup-model"
    assert [call["model"] for call in client.models.calls] == [
        "primary-model",
        "backup-model",
    ]

    # A call that fails on both models returns the deterministic fallback shape.
    failing = FakeClient(handler=lambda *_args: (_ for _ in ()).throw(RuntimeError("down")))
    failed_box = _toolbox(session_ids=["s_a"])
    failed_run = run_evidence_agent(
        failed_box,
        settings=settings,
        rule_results=run_rules(_context()),
        client=failing,
    )
    assert failed_run.mode == "fallback"
    assert failed_run.fallback_used is True
    assert failed_run.fallback_reason == "model_error"
    assert "RuntimeError" in (failed_run.error or "")
    assert [entry.name for entry in failed_run.log] == [
        "list_consented_sessions",
        *["run_rule"] * len(run_rules(_context())),
        "finalize",
    ]
    assert all(entry.phase == "fallback" for entry in failed_run.log)

    # The no-key fallback has exactly the same entries and log shape.
    no_key = _toolbox(session_ids=["s_a"])
    no_key_run = run_evidence_agent(
        no_key,
        settings=settings,
        rule_results=run_rules(_context()),
        client=None,
    )
    assert no_key_run.fallback_reason == "no_api_key"
    assert no_key_run.log == failed_run.log
    assert no_key_run.metadata()["fallback_used"] is True

    # A model that answers with no tool call also falls back.
    silent = FakeClient(responses=[AgentResponse([])])
    silent_run = fallback_check = run_evidence_agent(
        _toolbox(session_ids=["s_a"]),
        settings=settings,
        rule_results=run_rules(_context()),
        client=silent,
    )
    assert fallback_check.mode == "fallback"
    assert silent_run.fallback_reason == "no_tool_call"


def test_agent_budget_exhaustion_runs_deterministic_fallback() -> None:
    settings = Settings(_env_file=None, agent_max_calls=2)
    client = FakeClient(
        responses=[
            AgentResponse([FakeFunctionCall("list_consented_sessions", {})]),
            AgentResponse(
                [FakeFunctionCall("get_session_features", {"session_id": "s_a"})]
            ),
        ]
    )
    toolbox = _toolbox(session_ids=["s_a"], max_calls=2)
    run = run_evidence_agent(
        toolbox, settings=settings, rule_results=run_rules(_context()), client=client
    )
    assert run.mode == "fallback"
    assert run.fallback_reason == "budget_exhausted"
    assert run.agent_calls == 2
    assert [entry.name for entry in run.log[:2]] == [
        "list_consented_sessions",
        "get_session_features",
    ]
    assert all(entry.phase == "fallback" for entry in run.log[2:])
    assert [entry.name for entry in run.log[2:]] == [
        "list_consented_sessions",
        *["run_rule"] * len(RULES),
        "finalize",
    ]


def test_agent_token_ceiling_triggers_deterministic_fallback() -> None:
    settings = Settings(_env_file=None, agent_max_calls=8, agent_token_ceiling=60)
    client = FakeClient(
        responses=[
            AgentResponse([FakeFunctionCall("list_consented_sessions", {})]),
            AgentResponse(
                [FakeFunctionCall("finalize", {"status_hint": "verified", "notes": "x"})]
            ),
        ]
    )
    toolbox = _toolbox(session_ids=["s_a", "s_b"])
    run = run_evidence_agent(
        toolbox, settings=settings, rule_results=run_rules(_context()), client=client
    )
    assert run.mode == "fallback"
    assert run.fallback_used is True
    assert run.fallback_reason == "token_ceiling"
    assert len(client.models.calls) == 1
    assert run.log[0].name == "list_consented_sessions"
    assert run.log[0].phase == "agent"
    assert all(entry.phase == "fallback" for entry in run.log[1:])
    assert run.log[-1].name == "finalize"


def test_fallback_runs_all_rules_on_all_consented_sessions() -> None:
    context = _context()
    rules = run_rules(context)
    toolbox = _toolbox(session_ids=["s_a", "s_b"], max_calls=1)
    settings = Settings(_env_file=None, agent_max_calls=1)
    run = fallback_all_rules(toolbox, rules, settings, reason="test")
    assert run.fallback_used is True
    assert run.fallback_reason == "test"
    rule_entries = [entry for entry in run.log if entry.name == "run_rule"]
    assert [entry.args["rule_id"] for entry in rule_entries] == [
        result.rule_id for result in rules
    ]
    assert all(entry.args["sessions"] == ["s_a", "s_b"] for entry in rule_entries)
    assert run.agent_calls == 0  # fallback steps do not consume the agent budget
    assert run.status_hint == "fallback"
    # Sanity: the rule used by the manual loop test exists and produced a result.
    assert r8_claims.evaluate(context).rule_id == "R8"
    assert OrchestratorState.CHECKING.value == "CHECKING"
