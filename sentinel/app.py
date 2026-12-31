"""FastAPI application for the Sentinel prototype (spec section 10, D2 + D3 + D4 scope).

D2 exposes the validation path and the review console v1:
ingest a synthetic persona batch -> list a worker's sessions -> record consent
-> run the deterministic rules and router -> inspect a validation -> review
queue and approve/reject decisions -> the `/review` page.

D3 adds the record path: issue a signed record from a verified validation,
revoke it, create holder-bound presentations with selective disclosure, the
public presentation JSON, a server-side QR SVG, `/.well-known/issuer.json`,
and the `/app` (worker) and `/v/{id}` (verifier) pages.

D4 adds the Web3 path: the chain configuration endpoint, the anchor endpoint
that verifies a Sepolia transaction receipt before storing it, and the
`/issue` operator page (MetaMask). The verifier page checks the registry
directly in the browser.

Stable errors always use `{"error": {"code": "...", "message": "..."}}`.
The database, the mock signer and the issuer/holder keys are opened lazily on
first use so importing `sentinel.app:app` never touches `data/` or `keys/`.
"""

from __future__ import annotations

import io
import threading
from collections.abc import Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal, NoReturn

import qrcode
import qrcode.image.svg
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import Body, Depends, FastAPI, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from starlette.exceptions import HTTPException as StarletteHTTPException

from sentinel.anchor import AnchorError, JsonRpcClient, anchor_record, chain_config
from sentinel.claims import (
    MAX_FILE_BYTES,
    ClaimsError,
    check_claims,
    extract_resume_text,
    sample_resumes,
)
from sentinel.config import Settings, get_settings
from sentinel.consent import ConsentError, create_consent
from sentinel.db import open_database, session_scope
from sentinel.demo import persona_catalog, seed_demo
from sentinel.features import session_summaries_for_user
from sentinel.generator.mock_signer import MockRingsSigner
from sentinel.generator.personas import PERSONAS, batch_id_for, generate_batch
from sentinel.ingest import DuplicateBatchError, ingest_batch
from sentinel.issuer import (
    IssuerError,
    build_record,
    issuer_document,
    record_metadata,
    revocations_public,
    revoke_record,
)
from sentinel.keys import load_private_key
from sentinel.models import Consent, Presentation, Record, ReviewItem, User, Validation
from sentinel.models import LogBatch as LogBatchRow
from sentinel.presenter import PresenterError, create_presentation
from sentinel.review import (
    DEMO_REVIEWER,
    ReviewError,
    decide_review_item,
    list_review_queue,
)
from sentinel.rules import RULE_TITLES
from sentinel.startup import (
    check_chain,
    check_database,
    check_keys,
    check_llm,
    emit_startup_report,
    validate_settings,
)
from sentinel.summary import LIMITATIONS_EN, Language, summary_for_language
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


class RecordRequest(BaseModel):
    """Body of `POST /api/records`."""

    model_config = ConfigDict(extra="forbid")

    validation_id: str = Field(min_length=1)


class RevokeRequest(BaseModel):
    """Body of `POST /api/records/{id}/revoke` (revoke_tx is optional until D4)."""

    model_config = ConfigDict(extra="forbid")

    reason: str
    revoke_tx: str | None = None


class PresentationRequest(BaseModel):
    """Body of `POST /api/presentations` (spec section 10)."""

    model_config = ConfigDict(extra="forbid")

    record_id: str = Field(min_length=1)
    fields: list[str]
    audience: str
    ttl_minutes: StrictInt


class AnchorRequest(BaseModel):
    """Body of `POST /api/records/{id}/anchor` (spec section 9.4)."""

    model_config = ConfigDict(extra="forbid")

    tx_hash: str = Field(min_length=1)
    block: StrictInt
    chain_id: StrictInt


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


def _issuer_key_for(app: FastAPI) -> ec.EllipticCurvePrivateKey:
    """Load the issuer private key lazily (records need it; nothing else does)."""
    key: ec.EllipticCurvePrivateKey | None = app.state.issuer_key
    if key is None:
        key_path = app.state.settings.issuer_key_path
        if not key_path.exists():
            raise ApiError(
                503,
                "keys_unavailable",
                "issuer key is missing; run `python -m sentinel.keys init`",
            )
        with app.state.factory_lock:
            key = app.state.issuer_key
            if key is None:
                key = load_private_key(key_path)
                app.state.issuer_key = key
    return key


def _holder_key_for(app: FastAPI) -> ec.EllipticCurvePrivateKey:
    """Load the holder (worker wallet) key lazily; the backend plays the wallet."""
    key: ec.EllipticCurvePrivateKey | None = app.state.holder_key
    if key is None:
        key_path = app.state.settings.holder_key_path
        if not key_path.exists():
            raise ApiError(
                503,
                "keys_unavailable",
                "holder key is missing; run `python -m sentinel.keys init`",
            )
        with app.state.factory_lock:
            key = app.state.holder_key
            if key is None:
                key = load_private_key(key_path)
                app.state.holder_key = key
    return key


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


_ISSUER_STATUS = {
    "validation_not_found": 404,
    "record_not_found": 404,
    "not_verified": 409,
    "already_revoked": 409,
}


def _raise_issuer_error(exc: IssuerError) -> NoReturn:
    raise ApiError(_ISSUER_STATUS.get(exc.code, 422), exc.code, str(exc))


_PRESENTER_STATUS = {
    "record_not_found": 404,
    "record_revoked": 409,
    "record_expired": 409,
}


def _raise_presenter_error(exc: PresenterError) -> NoReturn:
    raise ApiError(_PRESENTER_STATUS.get(exc.code, 422), exc.code, str(exc))


_CLAIMS_STATUS = {
    "validation_not_found": 404,
    "evidence_not_trusted": 409,
    "unsupported_file_type": 415,
    "file_too_large": 413,
    "too_many_pages": 422,
    "no_readable_text": 422,
    "unreadable_file": 422,
    "empty_resume": 422,
}


def _raise_claims_error(exc: ClaimsError) -> NoReturn:
    raise ApiError(_CLAIMS_STATUS.get(exc.code, 422), exc.code, str(exc))


_ANCHOR_STATUS = {
    "record_not_found": 404,
    "already_anchored": 409,
    "record_revoked": 409,
    "receipt_not_found": 409,
    "invalid_tx_hash": 400,
    "invalid_block": 400,
    "chain_mismatch": 400,
    "tx_failed": 400,
    "block_mismatch": 400,
    "wrong_registry": 400,
    "anchor_event_not_found": 400,
    "registry_not_configured": 503,
    "rpc_not_configured": 503,
    "rpc_unavailable": 503,
    "rpc_chain_mismatch": 502,
    "rpc_error": 502,
    "invalid_chain_config": 503,
}


def _raise_anchor_error(exc: AnchorError) -> NoReturn:
    raise ApiError(_ANCHOR_STATUS.get(exc.code, 422), exc.code, str(exc))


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
        "limitations": LIMITATIONS_EN,
        "route_reasons": result.get("route_reasons", []),
        "findings": findings,
        "rules": result.get("rules", []),
        "sessions": result.get("sessions", []),
        "artifact_excerpts": result.get("artifact_excerpts", []),
        "agent_log": result.get("agent_log", []),
        "llm": result.get("llm"),
        "llm_skipped": result.get("llm_skipped"),
        "agent": result.get("agent"),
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
        _app.state.startup_issues = emit_startup_report(active_settings, WEB_DIR)
        yield

    app = FastAPI(title="Sentinel", version="0.2.0", lifespan=lifespan)
    app.state.settings = active_settings
    app.state.startup_issues = []
    app.state.session_factory = session_factory
    app.state.factory_lock = threading.Lock()
    app.state.signer = None
    app.state.issuer_key = None
    app.state.holder_key = None
    app.state.rpc_client = None
    app.state.summary_client = None
    app.state.llm_client = None
    app.state.agent_client = None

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

    @app.get("/api/demo/personas")
    def demo_personas() -> dict[str, Any]:
        """Scenario cards for the worker app: id, title and one-sentence description."""
        return {"personas": persona_catalog()}

    @app.post("/api/demo/seed")
    def demo_seed(
        request: Request,
        db: Annotated[Session, Depends(get_db)],
    ) -> dict[str, Any]:
        """Seed the four demo scenarios (demo mode only, idempotent)."""
        if not app.state.settings.sentinel_demo_mode:
            raise ApiError(
                403,
                "demo_mode_disabled",
                "demo seeding is disabled; set SENTINEL_DEMO_MODE=true in .env to enable it",
            )
        return seed_demo(
            db,
            settings=app.state.settings,
            signer=_signer_for(request.app),
            issuer_key=_issuer_key_for(request.app),
            holder_key=_holder_key_for(request.app),
        )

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
                settings=app.state.settings,
                llm_client=app.state.llm_client,
                agent_client=app.state.agent_client,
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

    @app.get("/api/claims/samples")
    def claims_samples() -> dict[str, Any]:
        """Synthetic sample resumes for the "Use sample resume" picker."""
        return {"samples": sample_resumes()}

    @app.post("/api/claims/check")
    async def claims_check(
        request: Request,
        db: Annotated[Session, Depends(get_db)],
    ) -> dict[str, Any]:
        """Compare resume claims with verified work logs; never stores the resume."""
        content_type = request.headers.get("content-type", "").lower()
        validation_id: Any = None
        text: Any = None
        upload_name: str | None = None
        upload_bytes: bytes | None = None
        if content_type.startswith("multipart/form-data"):
            try:
                form = await request.form()
            except Exception as exc:
                raise ApiError(422, "invalid_request", "could not read the form upload") from exc
            validation_id = form.get("validation_id")
            text = form.get("text")
            upload = form.get("file")
            if upload is not None and hasattr(upload, "read"):
                upload_name = getattr(upload, "filename", None) or ""
                upload_bytes = await upload.read(MAX_FILE_BYTES + 1)
            await form.close()
        elif content_type.startswith("application/json"):
            try:
                payload = await request.json()
            except Exception as exc:
                raise ApiError(422, "invalid_request", "request body is not valid JSON") from exc
            if not isinstance(payload, dict):
                raise ApiError(422, "invalid_request", "request body must be a JSON object")
            validation_id = payload.get("validation_id")
            text = payload.get("text")
        else:
            raise ApiError(
                415,
                "unsupported_media_type",
                "send JSON {validation_id, text} or multipart form data with a file",
            )
        if not isinstance(validation_id, str) or not validation_id.strip():
            raise ApiError(422, "invalid_request", "validation_id is required")
        resume_text: str
        try:
            if upload_bytes is not None:
                resume_text = extract_resume_text(upload_name or "", upload_bytes)
            elif isinstance(text, str):
                resume_text = text
            else:
                raise ClaimsError(
                    "empty_resume", "provide pasted resume text or a .pdf, .docx or .txt file"
                )
            result = check_claims(
                db,
                validation_id=validation_id,
                text=resume_text,
                settings=app.state.settings,
                client=app.state.llm_client,
            )
        except ClaimsError as exc:
            _raise_claims_error(exc)
        return result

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

    # ------------------------------------------------------------------ D3: records

    @app.post("/api/records", status_code=201)
    def post_record(
        payload: RecordRequest,
        request: Request,
        db: Annotated[Session, Depends(get_db)],
    ) -> dict[str, Any]:
        """Issue a signed record from a verified validation (409 otherwise)."""
        try:
            record = build_record(
                db,
                validation_id=payload.validation_id,
                issuer_key=_issuer_key_for(request.app),
                holder_key=_holder_key_for(request.app),
                settings=app.state.settings,
                summary_client=request.app.state.summary_client,
            )
        except IssuerError as exc:
            _raise_issuer_error(exc)
        return record_metadata(record)

    @app.get("/api/records/{record_id}")
    def get_record(
        record_id: str,
        db: Annotated[Session, Depends(get_db)],
    ) -> dict[str, Any]:
        """Record metadata incl. record_hash and anchor info; salts never leave."""
        record = db.get(Record, record_id)
        if record is None:
            raise ApiError(
                404, "record_not_found", f"record {record_id!r} does not exist"
            )
        return record_metadata(record)

    @app.post("/api/records/{record_id}/revoke")
    def post_revoke(
        record_id: str,
        payload: RevokeRequest,
        db: Annotated[Session, Depends(get_db)],
    ) -> dict[str, Any]:
        """Revoke a record off-chain (optionally recording the D4 on-chain tx)."""
        try:
            revocation = revoke_record(
                db,
                record_id,
                reason=payload.reason,
                revoke_tx=payload.revoke_tx,
            )
        except IssuerError as exc:
            _raise_issuer_error(exc)
        return {
            "record_id": revocation.record_id,
            "revoked_at": revocation.revoked_at,
            "reason": revocation.reason,
            "revoke_tx": revocation.revoke_tx,
        }

    @app.get("/api/revocations")
    def get_revocations(
        db: Annotated[Session, Depends(get_db)],
    ) -> dict[str, Any]:
        """Public off-chain revocation list, checked live by the verifier page."""
        revocations = revocations_public(db)
        return {"count": len(revocations), "revocations": revocations}

    # ---------------------------------------------------------- D3: presentations

    @app.post("/api/presentations", status_code=201)
    def post_presentation(
        payload: PresentationRequest,
        request: Request,
        db: Annotated[Session, Depends(get_db)],
    ) -> dict[str, Any]:
        """Create a holder-bound presentation of chosen fields for one audience."""
        try:
            presentation = create_presentation(
                db,
                record_id=payload.record_id,
                fields=payload.fields,
                audience=payload.audience,
                ttl_minutes=payload.ttl_minutes,
                holder_key=_holder_key_for(request.app),
            )
        except PresenterError as exc:
            _raise_presenter_error(exc)
        return {
            "presentation_id": presentation.id,
            "record_id": presentation.record_id,
            "audience": presentation.audience,
            "fields": sorted(set(payload.fields)),
            "expires_at": presentation.expires_at,
            "verify_path": f"/v/{presentation.id}",
        }

    @app.get("/api/presentations/{presentation_id}")
    def get_presentation(
        presentation_id: str,
        db: Annotated[Session, Depends(get_db)],
    ) -> dict[str, Any]:
        """Public presentation JSON for the verifier (spec 8.3 shape exactly)."""
        presentation = db.get(Presentation, presentation_id)
        if presentation is None:
            raise ApiError(
                404,
                "presentation_not_found",
                f"presentation {presentation_id!r} does not exist",
            )
        return presentation.body

    @app.get("/api/presentations/{presentation_id}/qr")
    def presentation_qr(
        presentation_id: str,
        request: Request,
        db: Annotated[Session, Depends(get_db)],
    ) -> Response:
        """Server-side SVG QR code pointing at the public verify URL."""
        presentation = db.get(Presentation, presentation_id)
        if presentation is None:
            raise ApiError(
                404,
                "presentation_not_found",
                f"presentation {presentation_id!r} does not exist",
            )
        base = str(request.base_url).rstrip("/")
        verify_url = f"{base}/v/{presentation.id}"
        image = qrcode.make(verify_url, image_factory=qrcode.image.svg.SvgPathImage)
        buffer = io.BytesIO()
        image.save(buffer)
        return Response(content=buffer.getvalue(), media_type="image/svg+xml")

    @app.get("/api/summary/{record_id}")
    def get_summary(
        record_id: str,
        db: Annotated[Session, Depends(get_db)],
        lang: Annotated[Language, Query()] = "en",
    ) -> dict[str, Any]:
        """Summary and fixed limitations for one record in en, hi or mr."""
        record = db.get(Record, record_id)
        if record is None:
            raise ApiError(
                404, "record_not_found", f"record {record_id!r} does not exist"
            )
        fields: dict[str, Any] = (record.salts_json or {}).get("fields", {})
        summary, limitations, available = summary_for_language(fields, lang)
        if summary is None:
            raise ApiError(
                404,
                "summary_not_found",
                f"record {record_id} has no {lang} summary",
            )
        return {
            "record_id": record.id,
            "lang": lang,
            "summary": summary,
            "limitations": limitations,
            "available": available,
        }

    @app.post("/api/records/{record_id}/anchor")
    def post_anchor(
        record_id: str,
        payload: AnchorRequest,
        request: Request,
        db: Annotated[Session, Depends(get_db)],
    ) -> dict[str, Any]:
        """Verify the Sepolia transaction receipt for this anchor, then store it."""
        try:
            chain = chain_config(app.state.settings, WEB_DIR)
            rpc = request.app.state.rpc_client or JsonRpcClient(chain["rpcUrl"])
            record = anchor_record(
                db,
                record_id,
                tx_hash=payload.tx_hash,
                block=payload.block,
                chain_id=payload.chain_id,
                chain=chain,
                rpc=rpc,
            )
        except AnchorError as exc:
            _raise_anchor_error(exc)
        return record_metadata(record)

    @app.get("/api/config/chain")
    def get_chain_config() -> dict[str, Any]:
        """Chain id, read-only RPC URL, registry address and explorer for the front end."""
        try:
            return chain_config(app.state.settings, WEB_DIR)
        except AnchorError as exc:
            _raise_anchor_error(exc)

    @app.get("/api/health")
    def get_health(request: Request) -> dict[str, Any]:
        """Status of DB, keys, LLM path and chain RPC without leaking secrets."""
        settings = request.app.state.settings
        try:
            factory = _session_factory_for(request.app)
        except Exception as exc:  # broken DB path or permissions
            db_status: dict[str, Any] = {"status": "error", "ok": False, "detail": str(exc)}
        else:
            db_status = check_database(factory)
        keys_status = check_keys(settings)
        llm_status = check_llm(settings)
        chain_status = check_chain(settings, WEB_DIR, rpc=request.app.state.rpc_client)
        issues = validate_settings(settings, WEB_DIR)
        errors = [issue.to_dict() for issue in issues if issue.level == "error"]
        warnings = [issue.to_dict() for issue in issues if issue.level == "warning"]
        degraded = (
            not db_status["ok"]
            or not keys_status["ok"]
            or bool(errors)
            or chain_status["status"] in ("error", "unreachable", "wrong_network")
        )
        return {
            "status": "degraded" if degraded else "ok",
            "db": db_status,
            "keys": keys_status,
            "llm": llm_status,
            "chain": chain_status,
            "config": {"errors": errors, "warnings": warnings},
            "demo_mode": bool(settings.sentinel_demo_mode),
        }

    @app.get("/healthz", include_in_schema=False)
    def liveness() -> dict[str, str]:
        """Fast liveness probe for hosting platforms; never touches DB, keys or RPC."""
        return {"status": "ok"}

    @app.get("/api/config/demo")
    def get_demo_config() -> dict[str, Any]:
        """Demo-mode flag plus chain config, so pages show or hide demo-only controls."""
        try:
            chain = chain_config(app.state.settings, WEB_DIR)
        except AnchorError as exc:
            _raise_anchor_error(exc)
        return {"demo_mode": bool(app.state.settings.sentinel_demo_mode), "chain": chain}

    @app.get("/.well-known/issuer.json", include_in_schema=False)
    def well_known_issuer(request: Request) -> dict[str, Any]:
        """Issuer public keys (spec 8.4); the verifier shows the key fingerprint."""
        return issuer_document(_issuer_key_for(request.app), app.state.settings)

    @app.get("/app", include_in_schema=False)
    def worker_app_page() -> FileResponse:
        return FileResponse(WEB_DIR / "app.html")

    @app.get("/issue", include_in_schema=False)
    def issue_page() -> FileResponse:
        """Operator page: connect MetaMask, anchor or revoke on Sepolia."""
        return FileResponse(WEB_DIR / "issue.html")

    @app.get("/v/{presentation_id}", include_in_schema=False)
    def verifier_page(presentation_id: str) -> FileResponse:
        """The employer's verifier page; it fetches the presentation by id."""
        return FileResponse(WEB_DIR / "verify.html")

    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    @app.get("/", include_in_schema=False)
    def root() -> RedirectResponse:
        return RedirectResponse("/review", status_code=307)

    @app.get("/review", include_in_schema=False)
    def review_page() -> FileResponse:
        return FileResponse(WEB_DIR / "review.html")

    return app


app = create_app()
