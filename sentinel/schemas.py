"""Pydantic models at the boundaries: signed log batches (spec 7.1) and ingest results.

`StrictInt` everywhere so a float or numeric string can never slip into a
hashed or signed structure (spec rule: integers and strings only).
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

EventType = Literal[
    "session_start",
    "session_end",
    "task_completed",
    "workflow_built",
    "problem_solved",
    "idle",
]

IntegrityStatus = Literal["verified", "unverifiable"]


class Interaction(BaseModel):
    """Typing-rhythm summary for one event (all integers, milliseconds / milli-CV)."""

    model_config = ConfigDict(extra="forbid")

    actions: StrictInt = Field(ge=0)
    gap_mean_ms: StrictInt = Field(ge=0)
    gap_cv_milli: StrictInt = Field(ge=0)


class Artifact(BaseModel):
    """Synthetic artifact attached to a work event."""

    model_config = ConfigDict(extra="forbid")

    kind: str = Field(min_length=1)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    size_bytes: StrictInt = Field(ge=0)
    text: str


class Outcome(BaseModel):
    """Result reported for a work event."""

    model_config = ConfigDict(extra="forbid")

    success: StrictBool
    checks_passed: StrictInt = Field(ge=0)
    checks_total: StrictInt = Field(ge=0)


class LogEvent(BaseModel):
    """One hash-chained event in a log batch."""

    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    seq: StrictInt = Field(ge=0)
    prev_hash: str = Field(min_length=1)
    type: EventType
    started_at: str
    ended_at: str
    skill_tags: list[str]
    difficulty: StrictInt = Field(ge=1, le=5)
    interaction: Interaction | None = None
    artifact: Artifact | None = None
    outcome: Outcome | None = None


class LogBatch(BaseModel):
    """A signed batch of events from a log source (own schema, spec 7.1 [ASSUMPTION])."""

    model_config = ConfigDict(extra="forbid")

    batch_id: str = Field(min_length=1)
    user_ref: str = Field(min_length=1)
    events: list[LogEvent]
    chain_tip: str = Field(min_length=1)
    signer_kid: str = Field(min_length=1)
    signature: str = Field(min_length=1)


class CheckResult(BaseModel):
    """Outcome of one of the four ingest integrity checks."""

    name: str
    ok: bool
    detail: str


class IngestResult(BaseModel):
    """What ingest decided about one batch, with every check spelled out."""

    batch_id: str
    user_id: str
    status: IntegrityStatus
    checks: list[CheckResult]
    event_count: int
    stored: bool


def clean_schema_for_gemini(model: type[BaseModel]) -> dict[str, Any]:
    """Return pydantic's JSON schema with `additionalProperties` stripped.

    The google-genai SDK forwards the schema verbatim to the API, which rejects
    `additionalProperties: false` (emitted by pydantic's `extra="forbid"`). We
    drop the key and recurse into nested objects and array items so every
    sub-schema passes validation.
    """
    schema = model.model_json_schema()
    _strip_additional_properties(schema)
    return schema


def _strip_additional_properties(node: Any) -> None:
    if isinstance(node, dict):
        node.pop("additionalProperties", None)
        for value in node.values():
            _strip_additional_properties(value)
    elif isinstance(node, list):
        for item in node:
            _strip_additional_properties(item)
