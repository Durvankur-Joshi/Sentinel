"""FastAPI application for the Sentinel prototype (spec section 10, D2 scope).

D2 exposes the validation path and the review console v1:
ingest a synthetic persona batch -> list a worker's sessions -> record consent
-> run the deterministic rules and router -> inspect a validation -> review
queue and approve/reject decisions -> the `/review` page.

Stable errors always use `{"error": {"code": "...", "message": "..."}}`.
Other pages (`/app`, `/issue`, `/v/{id}`) and record endpoints arrive in later
phases; the database and signer are opened lazily on first use so importing
`sentinel.app:app` never touches `data/` or `keys/`.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal, NoReturn

from fastapi import Body, Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from starlette.exceptions import HTTPException as StarletteHTTPException

from sentinel.config import Settings, get_settings
from sentinel.consent import ConsentError, create_consent
from sentinel.db import open_database, session_scope
from sentinel.features import session_summaries_for_user
from sentinel.generator.mock_signer import MockRingsSigner
from sentinel.generator.personas import PERSONAS, batch_id_for, generate_batch
from sentinel.ingest import DuplicateBatchError, ingest_batch
from sentinel.models import Consent, ReviewItem, User, Validation
from sentinel.models import LogBatch as LogBatchRow
from sentinel.review import (
    DEMO_REVIEWER,
    ReviewError,
    decide_review_item,
    list_review_queue,
)
from sentinel.rules import RULE_TITLES
from sentinel.validation import (
    ValidationRequestError,
    findings_for_validation,
    run_validation,
)

WEB_DIR = Path(__file__).resolve().parent / "web"
REVIEW_STATES = ("pending", "approved", "rejected", "all")


class ApiError(Exception):
    """Raised by endpoints to return a stable error envelope."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


class IngestRequest(BaseModel):
    """Optional body for the demo ingest endpoint; seed picks the dev/test batch."""

    model_config = ConfigDict(extra="forbid")

    seed: StrictInt | None = Field(default=None, ge=0)


class ConsentRequest(BaseModel):
    """Body of `POST /api/consents` (spec section 10)."""

    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(min_length=1)
    session_ids: list[str]
    purpose: str
    ttl_days: StrictInt


class EvidenceRunRequest(BaseModel):
    """Body of `POST /api/evidence/run`."""

    model_config = ConfigDict(extra="forbid")

    consent_id: str = Field(min_length=1)


class DecisionRequest(BaseModel):
    """Body of `POST /api/review/{item_id}/decision`."""

    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "reject"]
    note: str


def _error_response(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message}},
    )


def _session_factory_for(app: FastAPI) -> sessionmaker[Session]:
    """Return the app's session factory, opening the configured DB on first use."""
    factory: sessionmaker[Session] | None = app.state.session_factory
    if factory is None:
        with app.state.factory_lock:
            factory = app.state.session_factory
            if factory is None:
                _engine, factory = open_database(app.state.settings)
                app.state.session_factory = factory
    return factory


def _signer_for(app: FastAPI) -> MockRingsSigner:
    """Load the mock Rings signer lazily from the configured keys directory."""
    signer: MockRingsSigner | None = app.state.signer
    if signer is None:
        key_path = app.state.settings.rings_sim_key_path
        if not key_path.exists():
            raise ApiError(
                503,
                "signer_unavailable",
                "mock Rings signer key is missing; run `python -m sentinel.keys init`",
            )
        signer = MockRingsSigner.from_key_file(key_path)
        app.state.signer = signer
    return signer


def get_db(request: Request) -> Iterator[Session]:
    """One transactional session per request (commit on success, rollback on error)."""
    factory = _session_factory_for(request.app)
    with session_scope(factory) as db:
        yield db


def _lowest_unused_seed(db: Session, persona: str) -> int:
    """Lowest seed whose batch id is not stored yet (so repeated calls add new data)."""
    seed = 0
    while db.get(LogBatchRow, batch_id_for(persona, seed)) is not None:
        seed += 1
    return seed


def _raise_consent_error(exc: ConsentError) -> NoReturn:
    status = 404 if exc.code == "unknown_user" else 422
    raise ApiError(status, exc.code, str(exc))


def _validation_payload(db: Session, validation: Validation) -> dict[str, Any]:
    """Full validation detail for the API and the review console."""
    result: dict[str, Any] = validation.result or {}
    consent = db.get(Consent, validation.consent_id)
    user = db.get(User, consent.user_id) if consent is not None else None
    item = db.scalars(
        select(ReviewItem).where(ReviewItem.validation_id == validation.id)
    ).first()
    findings = [
        {
            **finding.model_dump(mode="json"),
            "title": RULE_TITLES.get(finding.rule_id, "LLM Reviewer"),
        }
        for finding in findings_for_validation(db, validation.id)
    ]
    review_item = None
    if item is not None:
        review_item = {
            "item_id": item.id,
            "state": item.state,
            "reviewer": item.reviewer,
            "decision": item.decision,
            "note": item.note,
            "decided_at": item.decided_at,
        }
    return {
        "validation_id": validation.id,
        "consent_id": validation.consent_id,
        "user_id": user.id if user is not None else None,
        "display_name": user.display_name if user is not None else None,
        "status": validation.status,
        "routed_status": str(result.get("routed_status", validation.status)),
        "score_bp": validation.score_bp,
        "score": result.get("score"),
        "rules_version": validation.rules_version,
        "llm_used": validation.llm_used,
        "created_at": validation.created_at,
        "route_reasons": result.get("route_reasons", []),
        "findings": findings,
        "rules": result.get("rules", []),
        "sessions": result.get("sessions", []),
        "artifact_excerpts": result.get("artifact_excerpts", []),
        "agent_log": result.get("agent_log", []),
        "llm": result.get("llm"),
        "reviewed": bool(result.get("reviewed", False)),
        "review": result.get("review"),
        "review_item": review_item,
    }


def create_app(
    settings: Settings | None = None,
    session_factory: sessionmaker[Session] | None = None,
) -> FastAPI:
    """Build the FastAPI app; tests inject a temporary settings/DB factory."""
    active_settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> Iterator[None]:
        yield

    app = FastAPI(title="Sentinel", version="0.2.0", lifespan=lifespan)
    app.state.settings = active_settings
    app.state.session_factory = session_factory
    app.state.factory_lock = threading.Lock()
    app.state.signer = None

    @app.exception_handler(ApiError)
    async def _handle_api_error(_request: Request, exc: ApiError) -> JSONResponse:
        return _error_response(exc.status_code, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        first = exc.errors()[0] if exc.errors() else {}
        location = ".".join(str(part) for part in first.get("loc", ())) or "body"
        message = f"{location}: {first.get('msg', 'invalid request')}"
        return _error_response(422, "invalid_request", message)

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http_error(
        _request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        codes = {404: "not_found", 405: "method_not_allowed"}
        code = codes.get(exc.status_code, "http_error")
        message = str(exc.detail) if exc.detail else code.replace("_", " ")
        return _error_response(exc.status_code, code, message)

    @app.exception_handler(Exception)
    async def _handle_unexpected(_request: Request, _exc: Exception) -> JSONResponse:
        return _error_response(500, "internal_error", "internal server error")

    @app.post("/api/demo/ingest/{persona}", status_code=201)
    def demo_ingest(
        persona: str,
        request: Request,
        db: Annotated[Session, Depends(get_db)],
        payload: Annotated[IngestRequest | None, Body()] = None,
    ) -> dict[str, Any]:
        """Generate, verify and store one synthetic batch for a persona."""
        if persona not in PERSONAS:
            raise ApiError(
                404,
                "unknown_persona",
                f"unknown persona {persona!r}; expected one of {', '.join(PERSONAS)}",
            )
        seed = payload.seed if payload is not None else None
        if seed is None:
            seed = _lowest_unused_seed(db, persona)
        signer = _signer_for(request.app)
        batch = generate_batch(persona, seed, signer)
        try:
            result = ingest_batch(db, batch, signer.public_key)
        except DuplicateBatchError as exc:
            raise ApiError(409, "duplicate_batch", str(exc)) from exc
        body = result.model_dump(mode="json")
        body["seed"] = seed
        return body

    @app.get("/api/users/{user_id}/sessions")
    def user_sessions(
        user_id: str,
        db: Annotated[Session, Depends(get_db)],
    ) -> dict[str, Any]:
        """Sessions built from the user's verified batches, with stored features."""
        user = db.get(User, user_id)
        if user is None:
            raise ApiError(404, "unknown_user", f"user {user_id!r} does not exist")
        sessions = session_summaries_for_user(db, user_id)
        return {
            "user_id": user.id,
            "display_name": user.display_name,
            "sessions": [summary.model_dump(mode="json") for summary in sessions],
        }

    @app.post("/api/consents", status_code=201)
    def post_consent(
        payload: ConsentRequest,
        db: Annotated[Session, Depends(get_db)],
    ) -> dict[str, Any]:
        """Record which sessions a worker consents to validate and for how long."""
        try:
            consent = create_consent(
                db,
                user_id=payload.user_id,
                session_ids=payload.session_ids,
                purpose=payload.purpose,
                ttl_days=payload.ttl_days,
            )
        except ConsentError as exc:
            _raise_consent_error(exc)
        return {
            "consent_id": consent.id,
            "user_id": consent.user_id,
            "session_ids": list(consent.session_ids),
            "purpose": consent.purpose,
            "created_at": consent.created_at,
            "expires_at": consent.expires_at,
            "revoked": consent.revoked,
        }

    @app.post("/api/evidence/run", status_code=201)
    def evidence_run(
        payload: EvidenceRunRequest,
        db: Annotated[Session, Depends(get_db)],
    ) -> dict[str, Any]:
        """Run the deterministic validation path for one active consent."""
        try:
            validation = run_validation(
                db,
                payload.consent_id,
                rules_version=app.state.settings.rules_version,
            )
        except ValidationRequestError as exc:
            status = {"consent_not_found": 404, "consent_inactive": 409}.get(exc.code, 422)
            raise ApiError(status, exc.code, str(exc)) from exc
        result: dict[str, Any] = validation.result or {}
        item = db.scalars(
            select(ReviewItem).where(ReviewItem.validation_id == validation.id)
        ).first()
        return {
            "validation_id": validation.id,
            "consent_id": validation.consent_id,
            "status": validation.status,
            "routed_status": result.get("routed_status", validation.status),
            "score_bp": validation.score_bp,
            "reviewed": bool(result.get("reviewed", False)),
            "review_item_id": item.id if item is not None else None,
        }

    @app.get("/api/validations/{validation_id}")
    def get_validation(
        validation_id: str,
        db: Annotated[Session, Depends(get_db)],
    ) -> dict[str, Any]:
        """Everything behind one validation: score, findings, rules, timeline, review."""
        validation = db.get(Validation, validation_id)
        if validation is None:
            raise ApiError(
                404, "validation_not_found", f"validation {validation_id!r} does not exist"
            )
        return _validation_payload(db, validation)

    @app.get("/api/review/queue")
    def review_queue(
        db: Annotated[Session, Depends(get_db)],
        state: Annotated[
            Literal["pending", "approved", "rejected", "all"], Query()
        ] = "pending",
    ) -> dict[str, Any]:
        """Review queue entries with age and status (pending by default)."""
        items = list_review_queue(db, state=state)
        return {
            "state": state,
            "reviewer": DEMO_REVIEWER,
            "count": len(items),
            "items": [item.model_dump(mode="json") for item in items],
        }

    @app.post("/api/review/{item_id}/decision")
    def review_decision(
        item_id: str,
        payload: DecisionRequest,
        db: Annotated[Session, Depends(get_db)],
    ) -> dict[str, Any]:
        """Approve or reject one pending review item with a mandatory note."""
        try:
            item = decide_review_item(
                db, item_id, decision=payload.decision, note=payload.note
            )
        except ReviewError as exc:
            status = {
                "review_item_not_found": 404,
                "review_already_decided": 409,
            }.get(exc.code, 422)
            raise ApiError(status, exc.code, str(exc)) from exc
        validation = db.get(Validation, item.validation_id)
        return {
            "item_id": item.id,
            "validation_id": item.validation_id,
            "state": item.state,
            "decision": item.decision,
            "reviewer": item.reviewer,
            "note": item.note,
            "decided_at": item.decided_at,
            "validation_status": validation.status if validation is not None else None,
        }

    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    @app.get("/", include_in_schema=False)
    def root() -> RedirectResponse:
        return RedirectResponse("/review", status_code=307)

    @app.get("/review", include_in_schema=False)
    def review_page() -> FileResponse:
        return FileResponse(WEB_DIR / "review.html")

    return app


app = create_app()
