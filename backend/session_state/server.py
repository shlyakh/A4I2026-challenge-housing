"""Production FastAPI Backend & Pluggable ADK Gateway for Multi-Agent Session State.

Exposes:
1. Health & Readiness probes (`GET /healthz`, `GET /readyz`)
2. Full Collaborative Intake REST API (`/api/v1/cases/**`, `/api/v1/tasks`) backed by
   Tier 2 FirestoreCaseStateStore (OCC + TTL task leases + append-only notes & events)
3. Tier 1 Private ADK Session Management (`/api/v1/sessions`) backed by FirestoreSessionService
4. Pluggable ADK Agent Chat Gateway (`POST /api/v1/chat`) — wire in ANY teammate's
   ADK `root_agent` via one env var:
       ADK_AGENT_MODULE=housing_navigator.agent:root_agent

Run locally:
    SESSION_STATE_BACKEND=memory ADK_SESSION_BACKEND=memory \
    SESSION_STATE_ALLOW_DEV_HEADERS=true \
    PYTHONPATH=backend:agent uvicorn session_state.server:app --reload --port 8080
"""

from __future__ import annotations

import importlib
import json
import logging
import os
import time
import uuid
from datetime import datetime
from typing import Any, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .adk_session_service import build_session_service
from .auth import FirestoreStaffDirectory, StaffDirectory, authenticate_request
from .models import ActorContext, CaseStatus, NoteType, Provenance
from .security import SecurityPolicyError, check_tool_permission
from .store import CaseStateStore, FirestoreCaseStateStore, build_case_state_store

logger = logging.getLogger("session_state.audit")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(_handler)
logger.setLevel(logging.INFO)


# ---------------------------------------------------------------------------
# Request / Response Schemas (Strict — NEVER accept actor_id/clinic_id/role!)
# ---------------------------------------------------------------------------


class OpenCaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_code: str = Field(min_length=3, max_length=64)
    metro_area: str = Field(min_length=2, max_length=64)
    census_tract_geoid: str = Field(pattern=r"^[0-9]{11}$")
    block_address: str = Field(min_length=3, max_length=200)
    hearing_deadline: Optional[datetime] = None
    seed_default_tasks: bool = True
    session_id: str = Field(default="web_ui", max_length=128)


class ClaimTaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    lease_minutes: int = Field(default=15, ge=5, le=30)
    session_id: str = Field(default="web_ui", max_length=128)


class RenewLeaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    lease_minutes: int = Field(default=15, ge=5, le=30)
    session_id: str = Field(default="web_ui", max_length=128)


class ReleaseLeaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    reason: str = Field(default="voluntary_handoff", max_length=300)
    session_id: str = Field(default="web_ui", max_length=128)


class ForceTakeoverRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    reason: str = Field(min_length=5, max_length=300)
    lease_minutes: int = Field(default=15, ge=5, le=30)
    session_id: str = Field(default="web_ui", max_length=128)


class CompleteTaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    output_summary: dict[str, Any] = Field(default_factory=dict)
    evidence_refs: list[str] = Field(default_factory=list)
    session_id: str = Field(default="web_ui", max_length=128)


class AppendNoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note_type: NoteType
    body: str = Field(min_length=1, max_length=2000)
    evidence_refs: list[str] = Field(default_factory=list)
    provenance: Provenance = Provenance.HUMAN_VERIFIED
    session_id: str = Field(default="web_ui", max_length=128)


class SaveBriefRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    brief_payload: dict[str, Any]
    submit_for_review: bool = False
    session_id: str = Field(default="web_ui", max_length=128)


class UpdateCaseStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    new_status: CaseStatus
    reason: str = Field(default="", max_length=300)
    session_id: str = Field(default="web_ui", max_length=128)


class CreateSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    active_case_id: Optional[str] = None
    initial_state: dict[str, Any] = Field(default_factory=dict)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=8000)
    session_id: Optional[str] = None
    active_case_id: Optional[str] = None


def _load_agent_from_env() -> Optional[Any]:
    """Dynamically load a teammate's ADK root_agent via `ADK_AGENT_MODULE=pkg.mod:attr`."""
    spec = os.environ.get("ADK_AGENT_MODULE", "").strip()
    if not spec:
        return None
    if ":" in spec:
        mod_name, attr_name = spec.split(":", 1)
    else:
        mod_name, attr_name = spec, "root_agent"
    module = importlib.import_module(mod_name)
    return getattr(module, attr_name)


def _handle_domain_error(exc: Exception) -> HTTPException:
    if isinstance(exc, SecurityPolicyError):
        msg = str(exc)
        if "Policy violation" in msg:
            return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=msg)
        if "Unauthenticated" in msg or "Invalid " in msg:
            return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=msg)
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=msg)
    if isinstance(exc, KeyError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Internal error.")


def create_app(
    *,
    state_store: Optional[CaseStateStore] = None,
    session_service: Optional[Any] = None,
    staff_directory: Optional[StaffDirectory] = None,
    root_agent: Optional[Any] = None,
    app_name: str = "a4i_housing_navigator",
    allow_dev_headers: Optional[bool] = None,
) -> FastAPI:
    """Build the production FastAPI backend with Tier 1 + Tier 2 Firestore state."""
    store = state_store or build_case_state_store()
    sess_svc = session_service or build_session_service()
    directory = staff_directory
    if directory is None and isinstance(store, FirestoreCaseStateStore):
        directory = FirestoreStaffDirectory()

    loaded_agent = root_agent if root_agent is not None else _load_agent_from_env()
    runner: Optional[Any] = None
    if loaded_agent is not None:
        from google.adk.runners import Runner

        runner = Runner(
            app_name=app_name,
            agent=loaded_agent,
            session_service=sess_svc,
        )

    api = FastAPI(
        title="A4I Housing Navigator — Multi-Agent Session & Case Coordination Backend",
        version="1.0.0",
        description=(
            "Firestore-backed Tier 1 ADK SessionService + Tier 2 transactional case "
            "coordination API enabling multiple paralegals and AI agents to collaborate "
            "with optimistic concurrency control, TTL task leases, and zero-trust RBAC."
        ),
    )

    cors_raw = os.environ.get("CORS_ALLOW_ORIGINS", "http://localhost:3000,http://localhost:5173")
    cors_origins = [o.strip() for o in cors_raw.split(",") if o.strip()]
    api.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    # Structured Cloud Logging audit middleware (NEVER logs payloads or secrets)
    @api.middleware("http")
    async def audit_log_middleware(request: Request, call_next: Any) -> Any:
        req_id = request.headers.get("x-request-id") or str(uuid.uuid4())
        start = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
        actor: Optional[ActorContext] = getattr(request.state, "actor", None)
        logger.info(
            json.dumps(
                {
                    "severity": "INFO",
                    "event": "http_audit",
                    "request_id": req_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": response.status_code,
                    "latency_ms": elapsed_ms,
                    "actor_id": actor.actor_id if actor else None,
                    "role": actor.role.value if actor else None,
                    "clinic_id": actor.clinic_id if actor else None,
                    "auth_source": actor.auth_source if actor else None,
                }
            )
        )
        response.headers["X-Request-Id"] = req_id
        return response

    async def get_actor(request: Request) -> ActorContext:
        try:
            actor = await authenticate_request(
                request.headers,
                staff_directory=directory,
                allow_dev_headers=allow_dev_headers,
            )
            request.state.actor = actor
            return actor
        except SecurityPolicyError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=str(exc),
            ) from exc

    # -----------------------------------------------------------------------
    # Health & Readiness Probes (Unauthenticated for Cloud Run)
    # -----------------------------------------------------------------------

    @api.get("/health")
    @api.get("/healthz")
    async def healthz() -> dict[str, Any]:
        return {
            "status": "ok",
            "state_store": type(store).__name__,
            "session_service": type(sess_svc).__name__,
            "agent_wired": runner is not None,
        }

    @api.get("/readyz")
    async def readyz() -> dict[str, Any]:
        return {
            "ready": True,
            "state_store": type(store).__name__,
            "session_service": type(sess_svc).__name__,
            "agent_wired": runner is not None,
        }

    # -----------------------------------------------------------------------
    # Tier 2 Shared Collaborative Case & Task Coordination API
    # -----------------------------------------------------------------------

    @api.post("/api/v1/cases")
    async def open_or_find_case_endpoint(
        body: OpenCaseRequest,
        actor: ActorContext = Depends(get_actor),
        idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    ) -> dict[str, Any]:
        try:
            check_tool_permission(actor, "open_or_find_intake_case")
            case, tasks, created = await store.open_or_find_case(
                actor=actor,
                session_id=body.session_id,
                case_code=body.case_code,
                metro_area=body.metro_area,
                census_tract_geoid=body.census_tract_geoid,
                block_address=body.block_address,
                hearing_deadline=body.hearing_deadline,
                seed_default_tasks=body.seed_default_tasks,
                idempotency_key=idempotency_key,
            )
            return {
                "created_new": created,
                "case": case.model_dump(mode="json"),
                "tasks": [t.model_dump(mode="json") for t in tasks],
            }
        except Exception as exc:
            raise _handle_domain_error(exc) from exc

    @api.get("/api/v1/cases/{case_id}/digest")
    async def get_digest_endpoint(
        case_id: str,
        session_id: str = Query(default="web_ui"),
        note_limit: int = Query(default=10, ge=1, le=25),
        advance_cursor: bool = Query(default=True),
        actor: ActorContext = Depends(get_actor),
    ) -> dict[str, Any]:
        try:
            check_tool_permission(actor, "get_case_coordination_digest")
            digest = await store.get_coordination_digest(
                actor=actor,
                session_id=session_id,
                case_id=case_id,
                note_limit=note_limit,
                advance_cursor=advance_cursor,
            )
            return {
                "case": digest.case.model_dump(mode="json"),
                "tasks": [t.model_dump(mode="json") for t in digest.tasks],
                "recent_notes": [n.model_dump(mode="json") for n in digest.recent_notes],
                "delta_events": [e.model_dump(mode="json") for e in digest.delta_events],
                "latest_brief": (
                    digest.latest_brief.model_dump(mode="json") if digest.latest_brief else None
                ),
                "digest_xml": digest.to_delimited_xml(),
            }
        except Exception as exc:
            raise _handle_domain_error(exc) from exc

    @api.get("/api/v1/tasks")
    async def list_clinic_tasks_endpoint(
        case_id: Optional[str] = Query(default=None),
        include_completed: bool = Query(default=False),
        actor: ActorContext = Depends(get_actor),
    ) -> dict[str, Any]:
        try:
            check_tool_permission(actor, "list_open_intake_tasks")
            tasks = await store.list_tasks(
                actor=actor,
                case_id=case_id,
                include_completed=include_completed,
            )
            return {
                "count": len(tasks),
                "tasks": [
                    {**t.model_dump(mode="json"), "lease_expired": t.is_lease_expired()}
                    for t in tasks
                ],
            }
        except Exception as exc:
            raise _handle_domain_error(exc) from exc

    @api.get("/api/v1/cases/{case_id}/tasks")
    async def list_case_tasks_endpoint(
        case_id: str,
        include_completed: bool = Query(default=True),
        actor: ActorContext = Depends(get_actor),
    ) -> dict[str, Any]:
        return await list_clinic_tasks_endpoint(
            case_id=case_id, include_completed=include_completed, actor=actor
        )

    @api.post("/api/v1/cases/{case_id}/tasks/{task_id}/claim")
    async def claim_task_endpoint(
        case_id: str,
        task_id: str,
        body: ClaimTaskRequest,
        actor: ActorContext = Depends(get_actor),
        idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    ) -> JSONResponse:
        try:
            check_tool_permission(actor, "claim_intake_task")
            res = await store.claim_task(
                actor=actor,
                session_id=body.session_id,
                case_id=case_id,
                task_id=task_id,
                expected_version=body.expected_version,
                lease_minutes=body.lease_minutes,
                idempotency_key=idempotency_key,
            )
            payload = {
                "status": "CLAIMED" if res.ok else "CONFLICT",
                "reason": res.reason,
                "task": res.task.model_dump(mode="json") if res.task else None,
                "alternative_open_tasks": res.alternative_open_tasks,
            }
            return JSONResponse(
                status_code=status.HTTP_200_OK if res.ok else status.HTTP_409_CONFLICT,
                content=payload,
            )
        except Exception as exc:
            raise _handle_domain_error(exc) from exc

    @api.post("/api/v1/cases/{case_id}/tasks/{task_id}/renew")
    async def renew_lease_endpoint(
        case_id: str,
        task_id: str,
        body: RenewLeaseRequest,
        actor: ActorContext = Depends(get_actor),
    ) -> JSONResponse:
        try:
            check_tool_permission(actor, "renew_task_lease")
            res = await store.renew_task_lease(
                actor=actor,
                session_id=body.session_id,
                case_id=case_id,
                task_id=task_id,
                expected_version=body.expected_version,
                lease_minutes=body.lease_minutes,
            )
            return JSONResponse(
                status_code=status.HTTP_200_OK if res.ok else status.HTTP_409_CONFLICT,
                content={
                    "status": "RENEWED" if res.ok else "CONFLICT",
                    "reason": res.reason,
                    "task": res.task.model_dump(mode="json") if res.task else None,
                },
            )
        except Exception as exc:
            raise _handle_domain_error(exc) from exc

    @api.post("/api/v1/cases/{case_id}/tasks/{task_id}/release")
    async def release_lease_endpoint(
        case_id: str,
        task_id: str,
        body: ReleaseLeaseRequest,
        actor: ActorContext = Depends(get_actor),
    ) -> JSONResponse:
        try:
            check_tool_permission(actor, "release_task_lease")
            res = await store.release_task_lease(
                actor=actor,
                session_id=body.session_id,
                case_id=case_id,
                task_id=task_id,
                expected_version=body.expected_version,
                reason=body.reason,
            )
            return JSONResponse(
                status_code=status.HTTP_200_OK if res.ok else status.HTTP_409_CONFLICT,
                content={
                    "status": "RELEASED" if res.ok else "CONFLICT",
                    "reason": res.reason,
                    "task": res.task.model_dump(mode="json") if res.task else None,
                },
            )
        except Exception as exc:
            raise _handle_domain_error(exc) from exc

    @api.post("/api/v1/cases/{case_id}/tasks/{task_id}/takeover")
    async def force_takeover_endpoint(
        case_id: str,
        task_id: str,
        body: ForceTakeoverRequest,
        actor: ActorContext = Depends(get_actor),
    ) -> JSONResponse:
        try:
            check_tool_permission(actor, "force_takeover_task")
            res = await store.force_takeover_task(
                actor=actor,
                session_id=body.session_id,
                case_id=case_id,
                task_id=task_id,
                expected_version=body.expected_version,
                reason=body.reason,
                lease_minutes=body.lease_minutes,
            )
            return JSONResponse(
                status_code=status.HTTP_200_OK if res.ok else status.HTTP_409_CONFLICT,
                content={
                    "status": "TAKEN_OVER" if res.ok else "CONFLICT",
                    "reason": res.reason,
                    "task": res.task.model_dump(mode="json") if res.task else None,
                },
            )
        except Exception as exc:
            raise _handle_domain_error(exc) from exc

    @api.post("/api/v1/cases/{case_id}/tasks/{task_id}/complete")
    async def complete_task_endpoint(
        case_id: str,
        task_id: str,
        body: CompleteTaskRequest,
        actor: ActorContext = Depends(get_actor),
        idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    ) -> JSONResponse:
        try:
            check_tool_permission(actor, "complete_intake_task")
            res = await store.complete_task(
                actor=actor,
                session_id=body.session_id,
                case_id=case_id,
                task_id=task_id,
                expected_version=body.expected_version,
                output_summary=body.output_summary,
                evidence_refs=body.evidence_refs,
                idempotency_key=idempotency_key,
            )
            return JSONResponse(
                status_code=status.HTTP_200_OK if res.ok else status.HTTP_409_CONFLICT,
                content={
                    "status": "COMPLETED" if res.ok else "CONFLICT",
                    "reason": res.reason,
                    "task": res.task.model_dump(mode="json") if res.task else None,
                },
            )
        except Exception as exc:
            raise _handle_domain_error(exc) from exc

    @api.post("/api/v1/cases/{case_id}/notes", status_code=status.HTTP_201_CREATED)
    async def append_note_endpoint(
        case_id: str,
        body: AppendNoteRequest,
        actor: ActorContext = Depends(get_actor),
        idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    ) -> dict[str, Any]:
        try:
            check_tool_permission(actor, "append_case_note")
            note = await store.append_note(
                actor=actor,
                session_id=body.session_id,
                case_id=case_id,
                note_type=body.note_type,
                body=body.body,
                evidence_refs=body.evidence_refs,
                provenance=body.provenance,
                idempotency_key=idempotency_key,
            )
            return {"status": "APPENDED", "note": note.model_dump(mode="json")}
        except Exception as exc:
            raise _handle_domain_error(exc) from exc

    @api.post("/api/v1/cases/{case_id}/briefs", status_code=status.HTTP_201_CREATED)
    async def save_brief_endpoint(
        case_id: str,
        body: SaveBriefRequest,
        actor: ActorContext = Depends(get_actor),
        idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    ) -> dict[str, Any]:
        try:
            check_tool_permission(actor, "save_brief_revision")
            brief = await store.save_brief_revision(
                actor=actor,
                session_id=body.session_id,
                case_id=case_id,
                brief_payload=body.brief_payload,
                submit_for_review=body.submit_for_review,
                idempotency_key=idempotency_key,
            )
            return {"status": "SAVED", "brief": brief.model_dump(mode="json")}
        except Exception as exc:
            raise _handle_domain_error(exc) from exc

    @api.post("/api/v1/cases/{case_id}/briefs/{revision_num}/approve")
    async def approve_brief_endpoint(
        case_id: str,
        revision_num: int,
        session_id: str = Query(default="web_ui"),
        actor: ActorContext = Depends(get_actor),
    ) -> dict[str, Any]:
        try:
            check_tool_permission(actor, "approve_brief_revision")
            brief = await store.approve_brief_revision(
                actor=actor,
                session_id=session_id,
                case_id=case_id,
                revision_num=revision_num,
            )
            return {"status": "APPROVED", "brief": brief.model_dump(mode="json")}
        except Exception as exc:
            raise _handle_domain_error(exc) from exc

    @api.patch("/api/v1/cases/{case_id}/status")
    async def update_case_status_endpoint(
        case_id: str,
        body: UpdateCaseStatusRequest,
        actor: ActorContext = Depends(get_actor),
    ) -> dict[str, Any]:
        try:
            check_tool_permission(actor, "update_case_status")
            case = await store.update_case_status(
                actor=actor,
                session_id=body.session_id,
                case_id=case_id,
                expected_version=body.expected_version,
                new_status=body.new_status,
                reason=body.reason,
            )
            return {"status": "UPDATED", "case": case.model_dump(mode="json")}
        except Exception as exc:
            raise _handle_domain_error(exc) from exc

    # -----------------------------------------------------------------------
    # Tier 1 ADK Private Sessions & Pluggable Agent Chat Gateway
    # -----------------------------------------------------------------------

    @api.post("/api/v1/sessions", status_code=status.HTTP_201_CREATED)
    async def create_session_endpoint(
        body: CreateSessionRequest,
        actor: ActorContext = Depends(get_actor),
    ) -> dict[str, Any]:
        init_state = dict(body.initial_state)
        if body.active_case_id:
            init_state["active_case_id"] = body.active_case_id
        session = await sess_svc.create_session(
            app_name=app_name,
            user_id=actor.actor_id,
            state=init_state,
        )
        return {
            "session_id": session.id,
            "user_id": session.user_id,
            "state": session.state,
        }

    @api.get("/api/v1/sessions")
    async def list_sessions_endpoint(
        actor: ActorContext = Depends(get_actor),
    ) -> dict[str, Any]:
        resp = await sess_svc.list_sessions(app_name=app_name, user_id=actor.actor_id)
        return {
            "sessions": [
                {
                    "session_id": s.id,
                    "last_update_time": s.last_update_time,
                    "active_case_id": s.state.get("active_case_id"),
                }
                for s in resp.sessions
            ]
        }

    @api.post("/api/v1/chat")
    async def chat_endpoint(
        body: ChatRequest,
        actor: ActorContext = Depends(get_actor),
    ) -> dict[str, Any]:
        if runner is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=(
                    "No ADK root_agent is wired into this backend yet. "
                    "Set ADK_AGENT_MODULE=<package.module:root_agent> (e.g. "
                    "'housing_navigator.agent:root_agent') to enable /api/v1/chat."
                ),
            )

        from google.genai import types as genai_types

        session_id = body.session_id
        if session_id:
            session = await sess_svc.get_session(
                app_name=app_name, user_id=actor.actor_id, session_id=session_id
            )
            if session is None:
                session = await sess_svc.create_session(
                    app_name=app_name,
                    user_id=actor.actor_id,
                    session_id=session_id,
                    state={"active_case_id": body.active_case_id} if body.active_case_id else {},
                )
        else:
            session = await sess_svc.create_session(
                app_name=app_name,
                user_id=actor.actor_id,
                state={"active_case_id": body.active_case_id} if body.active_case_id else {},
            )
            session_id = session.id

        state_delta: dict[str, Any] = {
            "temp:actor": actor,
            "temp:state_store": store,
        }
        if body.active_case_id:
            state_delta["active_case_id"] = body.active_case_id

        content = genai_types.Content(
            role="user",
            parts=[genai_types.Part.from_text(text=body.message)],
        )

        reply_chunks: list[str] = []
        tool_calls: list[str] = []
        async for event in runner.run_async(
            user_id=actor.actor_id,
            session_id=session_id,
            new_message=content,
            state_delta=state_delta,
        ):
            ev_content = getattr(event, "content", None)
            if ev_content and getattr(ev_content, "parts", None):
                for part in ev_content.parts:
                    if getattr(part, "text", None):
                        reply_chunks.append(part.text)
                    fn_call = getattr(part, "function_call", None)
                    if fn_call and getattr(fn_call, "name", None):
                        tool_calls.append(fn_call.name)

        updated_sess = await sess_svc.get_session(
            app_name=app_name, user_id=actor.actor_id, session_id=session_id
        )
        return {
            "session_id": session_id,
            "active_case_id": updated_sess.state.get("active_case_id") if updated_sess else None,
            "reply": "\n".join(reply_chunks).strip(),
            "tool_calls": tool_calls,
        }

    return api


# Default ASGI entrypoint for `uvicorn session_state.server:app`
app = create_app()
