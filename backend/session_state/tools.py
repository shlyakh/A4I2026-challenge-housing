"""ADK function tools for multi-paralegal intake coordination backed by Firestore.

SECURITY CONTRACT:
- NONE of these tools accept `actor_id`, `role`, or `clinic_id` as LLM parameters.
- Identity is read strictly from server-side `tool_context.state["temp:actor"]`.
- Every mutating call is protected by RBAC (`check_tool_permission`), PII redaction,
  `audit_*` quarantine, OCC `expected_version`, and idempotency keys.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from .models import (
    ActorContext,
    CaseStatus,
    NoteType,
    Provenance,
)
from .security import SecurityPolicyError, check_tool_permission
from .store import CaseStateStore, build_case_state_store

_DEFAULT_STORE: Optional[CaseStateStore] = None


def set_default_state_store(store: CaseStateStore) -> None:
    """Configure a process-wide Tier 2 CaseStateStore fallback (useful for `adk web`)."""
    global _DEFAULT_STORE
    _DEFAULT_STORE = store


def _get_store(tool_context: Any) -> CaseStateStore:
    store = tool_context.state.get("temp:state_store")
    if store is not None:
        return store
    global _DEFAULT_STORE
    if _DEFAULT_STORE is None:
        _DEFAULT_STORE = build_case_state_store()
    return _DEFAULT_STORE


def _get_actor(tool_context: Any) -> ActorContext:
    raw = tool_context.state.get("temp:actor")
    if isinstance(raw, ActorContext):
        return raw
    if isinstance(raw, dict):
        return ActorContext.model_validate(raw)
    raise SecurityPolicyError(
        "Unauthenticated tool invocation: missing verified server-side 'temp:actor'."
    )


def _get_session_id(tool_context: Any) -> str:
    sess = getattr(tool_context, "session", None)
    if sess is not None and getattr(sess, "id", None):
        return str(sess.id)
    return str(tool_context.state.get("temp:session_id", "unknown_session"))


def _make_idem_key(tool_context: Any, tool_name: str, suffix: str = "") -> str:
    sid = _get_session_id(tool_context)
    inv_id = getattr(tool_context, "invocation_id", None) or tool_context.state.get(
        "temp:invocation_id", "no_inv"
    )
    return f"{sid}:{inv_id}:{tool_name}:{suffix}"


async def open_or_find_intake_case(
    case_code: str,
    metro_area: str,
    census_tract_geoid: str,
    block_address: str,
    hearing_deadline_iso: Optional[str] = None,
    seed_default_tasks: bool = True,
    tool_context: Any = None,
) -> dict[str, Any]:
    """Open a new shared intake case (seeding standard tasks) or load an existing one.

    Args:
        case_code: Opaque clinic case identifier (e.g. 'CASE-NYC-2026-0412'). Never a tenant name.
        metro_area: Target metro (e.g. 'New York', 'San Francisco', 'Baton Rouge').
        census_tract_geoid: 11-character string FIPS tract GEOID (keep leading zeros).
        block_address: 100-block redacted address (never exact unit/apartment number).
        hearing_deadline_iso: Optional ISO-8601 housing court hearing timestamp.
        seed_default_tasks: If True and case is new, seeds 4 standard intake tasks.
    """
    actor = _get_actor(tool_context)
    check_tool_permission(actor, "open_or_find_intake_case")
    store = _get_store(tool_context)

    deadline = datetime.fromisoformat(hearing_deadline_iso) if hearing_deadline_iso else None
    case, tasks, created = await store.open_or_find_case(
        actor=actor,
        session_id=_get_session_id(tool_context),
        case_code=case_code,
        metro_area=metro_area,
        census_tract_geoid=census_tract_geoid,
        block_address=block_address,
        hearing_deadline=deadline,
        seed_default_tasks=seed_default_tasks,
        idempotency_key=_make_idem_key(tool_context, "open_or_find_intake_case", case_code),
    )
    # Track active case in Tier 1 session-local state so callbacks auto-hydrate digest
    tool_context.state["active_case_id"] = case.case_id
    tool_context.state["active_case_code"] = case.case_code
    return {
        "created_new": created,
        "case": case.model_dump(mode="json"),
        "tasks": [t.model_dump(mode="json") for t in tasks],
    }


async def get_case_coordination_digest(
    case_id: Optional[str] = None,
    note_limit: int = 10,
    tool_context: Any = None,
) -> dict[str, Any]:
    """Fetch a bounded summary of what other paralegals & agents did on this case.

    Includes active task leases, completed action items, attributed recent case notes,
    latest Stabilization Brief revision, and new events since this session's last turn.

    Args:
        case_id: Target case UUID. Defaults to the current session's `active_case_id`.
        note_limit: Max recent case notes to include (1..25).
    """
    actor = _get_actor(tool_context)
    check_tool_permission(actor, "get_case_coordination_digest")
    store = _get_store(tool_context)

    cid = case_id or tool_context.state.get("active_case_id")
    if not cid:
        return {
            "error": "NO_ACTIVE_CASE",
            "message": "Provide case_id or call open_or_find_intake_case first.",
        }
    tool_context.state["active_case_id"] = cid
    digest = await store.get_coordination_digest(
        actor=actor,
        session_id=_get_session_id(tool_context),
        case_id=cid,
        note_limit=max(1, min(note_limit, 25)),
    )
    xml_block = digest.to_delimited_xml()
    tool_context.state["temp:case_digest_xml"] = xml_block
    return {
        "case_id": digest.case.case_id,
        "case_code": digest.case.case_code,
        "new_event_count": len(digest.delta_events),
        "digest_xml": xml_block,
        "tasks": [t.model_dump(mode="json") for t in digest.tasks],
    }


async def list_open_intake_tasks(
    case_id: Optional[str] = None,
    include_completed: bool = False,
    tool_context: Any = None,
) -> dict[str, Any]:
    """List intake tasks for a case (or across the clinic) with lease status and versions.

    Args:
        case_id: Optional case UUID; omit to view all open tasks in your clinic queue.
        include_completed: Whether to include completed/cancelled tasks.
    """
    actor = _get_actor(tool_context)
    check_tool_permission(actor, "list_open_intake_tasks")
    store = _get_store(tool_context)

    tasks = await store.list_tasks(
        actor=actor,
        case_id=case_id,
        include_completed=include_completed,
    )
    return {
        "count": len(tasks),
        "tasks": [
            {
                **t.model_dump(mode="json"),
                "lease_expired": t.is_lease_expired(),
            }
            for t in tasks
        ],
    }


async def claim_intake_task(
    case_id: str,
    task_id: str,
    expected_version: int,
    lease_minutes: int = 15,
    tool_context: Any = None,
) -> dict[str, Any]:
    """Atomically claim an open (or lease-expired) intake task without overwriting peers.

    If another paralegal already holds an active lease or the version changed,
    returns `status="CONFLICT"` with the current owner and alternative open tasks.

    Args:
        case_id: Case UUID.
        task_id: Task UUID to claim.
        expected_version: Current `version` observed on the task (OCC guard).
        lease_minutes: Lease duration in minutes (5..30, default 15).
    """
    actor = _get_actor(tool_context)
    check_tool_permission(actor, "claim_intake_task")
    store = _get_store(tool_context)

    res = await store.claim_task(
        actor=actor,
        session_id=_get_session_id(tool_context),
        case_id=case_id,
        task_id=task_id,
        expected_version=expected_version,
        lease_minutes=lease_minutes,
        agent_name=getattr(tool_context, "agent_name", None),
        idempotency_key=_make_idem_key(tool_context, "claim_intake_task", f"{task_id}:{expected_version}"),
    )
    return {
        "status": "CLAIMED" if res.ok else "CONFLICT",
        "reason": res.reason,
        "task": res.task.model_dump(mode="json") if res.task else None,
        "alternative_open_tasks": res.alternative_open_tasks,
    }


async def renew_task_lease(
    case_id: str,
    task_id: str,
    expected_version: int,
    lease_minutes: int = 15,
    tool_context: Any = None,
) -> dict[str, Any]:
    """Extend an active task lease that you currently own."""
    actor = _get_actor(tool_context)
    check_tool_permission(actor, "renew_task_lease")
    store = _get_store(tool_context)

    res = await store.renew_task_lease(
        actor=actor,
        session_id=_get_session_id(tool_context),
        case_id=case_id,
        task_id=task_id,
        expected_version=expected_version,
        lease_minutes=lease_minutes,
    )
    return {
        "status": "RENEWED" if res.ok else "CONFLICT",
        "reason": res.reason,
        "task": res.task.model_dump(mode="json") if res.task else None,
    }


async def release_task_lease(
    case_id: str,
    task_id: str,
    expected_version: int,
    reason: str = "voluntary_handoff",
    tool_context: Any = None,
) -> dict[str, Any]:
    """Voluntarily release a claimed task back to the open queue for another paralegal."""
    actor = _get_actor(tool_context)
    check_tool_permission(actor, "release_task_lease")
    store = _get_store(tool_context)

    res = await store.release_task_lease(
        actor=actor,
        session_id=_get_session_id(tool_context),
        case_id=case_id,
        task_id=task_id,
        expected_version=expected_version,
        reason=reason,
    )
    return {
        "status": "RELEASED" if res.ok else "CONFLICT",
        "reason": res.reason,
        "task": res.task.model_dump(mode="json") if res.task else None,
    }


async def force_takeover_task(
    case_id: str,
    task_id: str,
    expected_version: int,
    reason: str,
    lease_minutes: int = 15,
    tool_context: Any = None,
) -> dict[str, Any]:
    """Supervising-attorney-only override of an active task lease with audit reason."""
    actor = _get_actor(tool_context)
    check_tool_permission(actor, "force_takeover_task")
    store = _get_store(tool_context)

    res = await store.force_takeover_task(
        actor=actor,
        session_id=_get_session_id(tool_context),
        case_id=case_id,
        task_id=task_id,
        expected_version=expected_version,
        reason=reason,
        lease_minutes=lease_minutes,
    )
    return {
        "status": "TAKEN_OVER" if res.ok else "CONFLICT",
        "reason": res.reason,
        "task": res.task.model_dump(mode="json") if res.task else None,
    }


async def complete_intake_task(
    case_id: str,
    task_id: str,
    expected_version: int,
    output_summary: dict[str, Any],
    evidence_refs: Optional[list[str]] = None,
    tool_context: Any = None,
) -> dict[str, Any]:
    """Mark a claimed intake task complete and persist structured, cited outputs.

    Args:
        case_id: Case UUID.
        task_id: Task UUID currently claimed by the caller.
        expected_version: Current `version` of the claimed task.
        output_summary: Structured findings dict (zero PII, zero `audit_*` keys).
        evidence_refs: List of public record IDs (e.g. `['NYC-19346102', 'BUL-NY-02']`).
    """
    actor = _get_actor(tool_context)
    check_tool_permission(actor, "complete_intake_task")
    store = _get_store(tool_context)

    res = await store.complete_task(
        actor=actor,
        session_id=_get_session_id(tool_context),
        case_id=case_id,
        task_id=task_id,
        expected_version=expected_version,
        output_summary=output_summary,
        evidence_refs=evidence_refs,
        agent_name=getattr(tool_context, "agent_name", None),
        idempotency_key=_make_idem_key(tool_context, "complete_intake_task", f"{task_id}:{expected_version}"),
    )
    return {
        "status": "COMPLETED" if res.ok else "CONFLICT",
        "reason": res.reason,
        "task": res.task.model_dump(mode="json") if res.task else None,
    }


async def append_case_note(
    case_id: str,
    note_type: str,
    body: str,
    evidence_refs: Optional[list[str]] = None,
    provenance: str = "ai_draft",
    tool_context: Any = None,
) -> dict[str, Any]:
    """Append an immutable, PII-scrubbed case note attributed to the current user.

    Never overwrites other paralegals' notes.

    Args:
        case_id: Case UUID.
        note_type: One of intake_fact, evidence_finding, decoy_exclusion, handoff,
            attorney_directive, blocker.
        body: Concise note text (<=2000 chars, zero tenant PII or `audit_*` shares).
        evidence_refs: Referenced record IDs (e.g. `['DECOY-NEWY-02', 'STAT-NY-01']`).
        provenance: Either `human_verified` or `ai_draft`.
    """
    actor = _get_actor(tool_context)
    check_tool_permission(actor, "append_case_note")
    store = _get_store(tool_context)

    note = await store.append_note(
        actor=actor,
        session_id=_get_session_id(tool_context),
        case_id=case_id,
        note_type=NoteType(note_type),
        body=body,
        evidence_refs=evidence_refs,
        provenance=Provenance(provenance),
        agent_name=getattr(tool_context, "agent_name", None),
        idempotency_key=_make_idem_key(tool_context, "append_case_note", f"{case_id}:{note_type}:{body[:32]}"),
    )
    return {"status": "APPENDED", "note": note.model_dump(mode="json")}


async def save_brief_revision(
    case_id: str,
    brief_payload: dict[str, Any],
    submit_for_review: bool = False,
    tool_context: Any = None,
) -> dict[str, Any]:
    """Save an immutable next revision of the Tenant Stabilization Brief."""
    actor = _get_actor(tool_context)
    check_tool_permission(actor, "save_brief_revision")
    store = _get_store(tool_context)

    brief = await store.save_brief_revision(
        actor=actor,
        session_id=_get_session_id(tool_context),
        case_id=case_id,
        brief_payload=brief_payload,
        submit_for_review=submit_for_review,
        agent_name=getattr(tool_context, "agent_name", None),
        idempotency_key=_make_idem_key(tool_context, "save_brief_revision", case_id),
    )
    return {"status": "SAVED", "brief": brief.model_dump(mode="json")}


async def approve_brief_revision(
    case_id: str,
    revision_num: int,
    tool_context: Any = None,
) -> dict[str, Any]:
    """Supervising-attorney-only approval of a Stabilization Brief revision."""
    actor = _get_actor(tool_context)
    check_tool_permission(actor, "approve_brief_revision")
    store = _get_store(tool_context)

    brief = await store.approve_brief_revision(
        actor=actor,
        session_id=_get_session_id(tool_context),
        case_id=case_id,
        revision_num=revision_num,
    )
    return {"status": "APPROVED", "brief": brief.model_dump(mode="json")}


async def update_case_status(
    case_id: str,
    expected_version: int,
    new_status: str,
    reason: str = "",
    tool_context: Any = None,
) -> dict[str, Any]:
    """Supervising-attorney-only OCC-guarded case status transition."""
    actor = _get_actor(tool_context)
    check_tool_permission(actor, "update_case_status")
    store = _get_store(tool_context)

    case = await store.update_case_status(
        actor=actor,
        session_id=_get_session_id(tool_context),
        case_id=case_id,
        expected_version=expected_version,
        new_status=CaseStatus(new_status),
        reason=reason,
    )
    return {"status": "UPDATED", "case": case.model_dump(mode="json")}


def get_coordination_tools() -> list[Any]:
    """Return the complete drop-in ADK tool list for multi-paralegal coordination."""
    return [
        open_or_find_intake_case,
        get_case_coordination_digest,
        list_open_intake_tasks,
        claim_intake_task,
        renew_task_lease,
        release_task_lease,
        force_takeover_task,
        complete_intake_task,
        append_case_note,
        save_brief_revision,
        approve_brief_revision,
        update_case_status,
    ]
