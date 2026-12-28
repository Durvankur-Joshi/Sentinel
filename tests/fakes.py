"""Fake Google GenAI clients for D5 tests (never touches the network)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


class FakeFunctionCall:
    """Mimics google.genai FunctionCall (name + args)."""

    def __init__(self, name: str, args: dict[str, Any] | None = None) -> None:
        self.name = name
        self.args = args or {}


class AgentResponse:
    """Mimics the parts of a GenerateContentResponse the Evidence Agent reads."""

    def __init__(self, calls: list[FakeFunctionCall] | None = None) -> None:
        self.function_calls = list(calls or [])
        self.candidates: list[Any] = []


class TextResponse:
    """Mimics the parts of a GenerateContentResponse the reviewer/summary read."""

    def __init__(self, *, text: str | None = None, parsed: Any = None) -> None:
        self.text = text
        self.parsed = parsed


class FakeModels:
    """Records every call and delegates to a handler or a response script."""

    def __init__(
        self,
        handler: Callable[[str, Any, Any], Any] | None = None,
        responses: list[Any] | None = None,
    ) -> None:
        self.handler = handler
        self.responses = responses
        self.calls: list[dict[str, Any]] = []

    def generate_content(self, *, model: str, contents: Any, config: Any) -> Any:
        self.calls.append({"model": model, "contents": contents, "config": config})
        if self.responses is not None:
            if not self.responses:
                raise AssertionError("no scripted fake response left")
            item = self.responses.pop(0)
            if isinstance(item, BaseException):
                raise item
            if callable(item):
                return item(model, contents, config)
            return item
        assert self.handler is not None
        return self.handler(model, contents, config)


class FakeClient:
    """Minimal `client.models.generate_content` surface."""

    def __init__(
        self,
        handler: Callable[[str, Any, Any], Any] | None = None,
        responses: list[Any] | None = None,
    ) -> None:
        self.models = FakeModels(handler=handler, responses=responses)
