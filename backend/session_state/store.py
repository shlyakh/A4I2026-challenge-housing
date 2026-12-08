"""Transactional Tier 2 Shared Case State Store (Firestore + In-Memory test double).

Firestore Collection Hierarchy:
    clinics/{clinic_id}/cases/{case_id}
    clinics/{clinic_id}/cases/{case_id}/tasks/{task_id}
    clinics/{clinic_id}/cases/{case_id}/notes/{note_id}
    clinics/{clinic_id}/cases/{case_id}/briefs/{revision_num}
    clinics/{clinic_id}/cases/{case_id}/events/{event_seq_padded}
    clinics/{clinic_id}/cases/{case_id}/cursors/{session_id}
    clinics/{clinic_id}/idempotency/{key_hash}

Concurrency Guarantees:
- Every task claim, lease renewal, takeover, completion, note append, and brief save
  executes inside an atomic Firestore transaction (`@firestore.async_transactional`).
- Optimistic Concurrency Control (`expected_version`) + TTL leasing (`lease_expires_at`)
  ensure three paralegals racing on the same intake task NEVER overwrite each other.
- Idempotency keys stored inside the same transaction prevent duplicate writes on retries.
- Notes and events are strictly append-only (never updated in place).
"""

from __future__ import annotations

import abc
import asyncio
import hashlib
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from .models import (
    ActorContext,
    ActorRole,
    BriefRevision,
    BriefStatus,
    CaseEvent,
    CaseNote,
    CaseRecord,
    CaseStatus,
    CoordinationDigest,
    IntakeTask,
    NoteType,
    Provenance,
    TaskMutationResult,
    TaskStatus,
    TaskType,
    utc_now,
)
from .security import SecurityPolicyError, sanitize_payload

DEFAULT_SEED_TASKS: list[tuple[TaskType, str, int]] = [
    (
        TaskType.CORROBORATE_311,
        "Corroborate open residential 100-block 311/HPD habitability records & audit decoys",
        1,
    ),
    (
        TaskType.VERIFY_STATUTE,
        "Match municipal housing ordinance statutes & pre-hearing statutory defenses",
        1,
    ),
    (
        TaskType.MATCH_RELIEF_FUND,
        "Screen eligible emergency rental stabilization funds & habitability prerequisites",
        2,
    ),
    (
        TaskType.DRAFT_BRIEF,
        "Synthesize Tenant Stabilization Brief & attorney intake memo",
        2,
    ),
]


def _hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:40]


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_event_doc_id(seq: int) -> str:
    return f"{seq:012d}"


def _serialize_model(model: Any) -> dict[str, Any]:
    return model.model_dump(mode="python")


class CaseStateStore(abc.ABC):
    """Abstract transactional interface for Tier 2 shared coordination state."""

    @abc.abstractmethod
    async def open_or_find_case(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_code: str,
        metro_area: str,
        census_tract_geoid: str,
        block_address: str,
        hearing_deadline: Optional[datetime] = None,
        seed_default_tasks: bool = True,
        idempotency_key: Optional[str] = None,
    ) -> tuple[CaseRecord, list[IntakeTask], bool]:
        """Return (case, tasks, created_new). Scoped strictly to `actor.clinic_id`."""

    @abc.abstractmethod
    async def list_tasks(
        self,
        *,
        actor: ActorContext,
        case_id: Optional[str] = None,
        include_completed: bool = True,
    ) -> list[IntakeTask]:
        """List tasks for a specific case or across the caller's clinic."""

    @abc.abstractmethod
    async def claim_task(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        task_id: str,
        expected_version: int,
        lease_minutes: int = 15,
        agent_name: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> TaskMutationResult:
        """Atomically claim an open or lease-expired task using OCC + TTL lease."""

    @abc.abstractmethod
    async def renew_task_lease(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        task_id: str,
        expected_version: int,
        lease_minutes: int = 15,
    ) -> TaskMutationResult:
        """Extend an active lease owned by `actor`."""

    @abc.abstractmethod
    async def release_task_lease(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        task_id: str,
        expected_version: int,
        reason: str = "voluntary_handoff",
    ) -> TaskMutationResult:
        """Return a claimed task back to `open` so another paralegal can pick it up."""

    @abc.abstractmethod
    async def force_takeover_task(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        task_id: str,
        expected_version: int,
        reason: str,
        lease_minutes: int = 15,
    ) -> TaskMutationResult:
        """Attorney-only override of an active task lease with mandatory audit reason."""

    @abc.abstractmethod
    async def complete_task(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        task_id: str,
        expected_version: int,
        output_summary: dict[str, Any],
        evidence_refs: Optional[list[str]] = None,
        agent_name: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> TaskMutationResult:
        """Atomically complete a claimed task and log its structured output."""

    @abc.abstractmethod
    async def append_note(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        note_type: NoteType,
        body: str,
        evidence_refs: Optional[list[str]] = None,
        provenance: Provenance = Provenance.AI_DRAFT,
        agent_name: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> CaseNote:
        """Append an immutable, PII-scrubbed, attributed note to a case."""

    @abc.abstractmethod
    async def save_brief_revision(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        brief_payload: dict[str, Any],
        submit_for_review: bool = False,
        agent_name: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> BriefRevision:
        """Save an immutable next-revision Tenant Stabilization Brief."""

    @abc.abstractmethod
    async def approve_brief_revision(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        revision_num: int,
    ) -> BriefRevision:
        """Attorney-only approval of a Stabilization Brief revision."""

    @abc.abstractmethod
    async def update_case_status(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        expected_version: int,
        new_status: CaseStatus,
        reason: str = "",
    ) -> CaseRecord:
        """Attorney-only OCC-guarded case lifecycle transition."""

    @abc.abstractmethod
    async def get_coordination_digest(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        note_limit: int = 10,
        event_limit: int = 20,
        advance_cursor: bool = True,
    ) -> CoordinationDigest:
        """Return bounded digest of tasks, notes, brief, and delta events since last turn."""


# ---------------------------------------------------------------------------
# In-Memory Transactional Implementation (Exact Contract Parity for Local/CI)
# ---------------------------------------------------------------------------


class InMemoryCaseStateStore(CaseStateStore):
    """Async-lock-protected in-memory store with exact OCC, TTL, and RLS semantics."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._cases: dict[tuple[str, str], CaseRecord] = {}
        self._case_code_idx: dict[tuple[str, str], str] = {}
        self._tasks: dict[tuple[str, str], dict[str, IntakeTask]] = {}
        self._notes: dict[tuple[str, str], list[CaseNote]] = {}
        self._briefs: dict[tuple[str, str], dict[int, BriefRevision]] = {}
        self._events: dict[tuple[str, str], list[CaseEvent]] = {}
        self._cursors: dict[tuple[str, str, str, str], int] = {}
        self._idempotency: dict[tuple[str, str], Any] = {}

    def _require_case(self, clinic_id: str, case_id: str) -> CaseRecord:
        case = self._cases.get((clinic_id, case_id))
        if case is None:
            raise KeyError(f"Case '{case_id}' not found in clinic '{clinic_id}'.")
        return case

    def _append_event_locked(
        self,
        *,
        case: CaseRecord,
        actor: ActorContext,
        session_id: str,
        event_type: str,
        summary: str,
        delta_payload: dict[str, Any],
        agent_name: Optional[str] = None,
    ) -> CaseEvent:
        now = utc_now()
        case.latest_event_seq += 1
        case.updated_by = actor.actor_id
        case.updated_at = now
        ev = CaseEvent(
            event_seq=case.latest_event_seq,
            event_id=str(uuid.uuid4()),
            case_id=case.case_id,
            clinic_id=case.clinic_id,
            actor_id=actor.actor_id,
            actor_name=actor.display_name,
            actor_role=actor.role,
            agent_name=agent_name,
            session_id=session_id,
            event_type=event_type,
            summary=summary[:500],
            delta_payload=delta_payload,
            created_at=now,
        )
        self._events[(case.clinic_id, case.case_id)].append(ev)
        return ev

    def _alternative_open_tasks_locked(
        self, clinic_id: str, case_id: str, exclude_task_id: str, now: datetime
    ) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for t in self._tasks.get((clinic_id, case_id), {}).values():
            if t.task_id == exclude_task_id:
                continue
            if t.status == TaskStatus.OPEN or t.is_lease_expired(now):
                out.append(
                    {
                        "task_id": t.task_id,
                        "task_type": t.task_type.value,
                        "title": t.title,
                        "priority": t.priority,
                        "version": t.version,
                    }
                )
        out.sort(key=lambda x: (x["priority"], x["task_id"]))
        return out[:5]

    async def open_or_find_case(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_code: str,
        metro_area: str,
        census_tract_geoid: str,
        block_address: str,
        hearing_deadline: Optional[datetime] = None,
        seed_default_tasks: bool = True,
        idempotency_key: Optional[str] = None,
    ) -> tuple[CaseRecord, list[IntakeTask], bool]:
        clean_block, _ = sanitize_payload(block_address)
        async with self._lock:
            existing_id = self._case_code_idx.get((actor.clinic_id, case_code))
            if existing_id:
                case = self._cases[(actor.clinic_id, existing_id)]
                tasks = sorted(
                    self._tasks[(actor.clinic_id, existing_id)].values(),
                    key=lambda t: (t.priority, t.created_at),
                )
                return case.model_copy(deep=True), [t.model_copy(deep=True) for t in tasks], False

            now = utc_now()
            case_id = str(uuid.uuid4())
            case = CaseRecord(
                case_id=case_id,
                clinic_id=actor.clinic_id,
                case_code=case_code,
                metro_area=metro_area,
                census_tract_geoid=census_tract_geoid,
                block_address=clean_block,
                hearing_deadline=_ensure_utc(hearing_deadline),
                status=CaseStatus.OPEN,
                version=1,
                latest_event_seq=0,
                created_by=actor.actor_id,
                updated_by=actor.actor_id,
                created_at=now,
                updated_at=now,
            )
            self._cases[(actor.clinic_id, case_id)] = case
            self._case_code_idx[(actor.clinic_id, case_code)] = case_id
            self._tasks[(actor.clinic_id, case_id)] = {}
            self._notes[(actor.clinic_id, case_id)] = []
            self._briefs[(actor.clinic_id, case_id)] = {}
            self._events[(actor.clinic_id, case_id)] = []

            seeded: list[IntakeTask] = []
            if seed_default_tasks:
                for ttype, title, prio in DEFAULT_SEED_TASKS:
                    t = IntakeTask(
                        task_id=str(uuid.uuid4()),
                        case_id=case_id,
                        clinic_id=actor.clinic_id,
                        task_type=ttype,
                        title=title,
                        priority=prio,
                        created_by=actor.actor_id,
                        created_at=now,
                        updated_at=now,
                    )
                    self._tasks[(actor.clinic_id, case_id)][t.task_id] = t
                    seeded.append(t)

            self._append_event_locked(
                case=case,
                actor=actor,
                session_id=session_id,
                event_type="CASE_OPENED",
                summary=f"Opened intake {case_code} ({clean_block}) with {len(seeded)} tasks.",
                delta_payload={"case_code": case_code, "seeded_tasks": len(seeded)},
            )
            return case.model_copy(deep=True), [t.model_copy(deep=True) for t in seeded], True

    async def list_tasks(
        self,
        *,
        actor: ActorContext,
        case_id: Optional[str] = None,
        include_completed: bool = True,
    ) -> list[IntakeTask]:
        async with self._lock:
            tasks: list[IntakeTask] = []
            if case_id:
                self._require_case(actor.clinic_id, case_id)
                tasks.extend(self._tasks[(actor.clinic_id, case_id)].values())
            else:
                for (cid, _), task_map in self._tasks.items():
                    if cid == actor.clinic_id:
                        tasks.extend(task_map.values())
            if not include_completed:
                tasks = [
                    t
                    for t in tasks
                    if t.status not in (TaskStatus.COMPLETED, TaskStatus.CANCELLED)
                ]
            tasks.sort(key=lambda t: (t.priority, t.created_at))
            return [t.model_copy(deep=True) for t in tasks]

    async def claim_task(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        task_id: str,
        expected_version: int,
        lease_minutes: int = 15,
        agent_name: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> TaskMutationResult:
        lease_minutes = max(5, min(lease_minutes, 30))
        async with self._lock:
            if idempotency_key:
                cached = self._idempotency.get((actor.clinic_id, _hash_key(idempotency_key)))
                if cached is not None:
                    return cached.model_copy(deep=True)

            case = self._require_case(actor.clinic_id, case_id)
            task = self._tasks[(actor.clinic_id, case_id)].get(task_id)
            if task is None:
                raise KeyError(f"Task '{task_id}' not found on case '{case_id}'.")

            now = utc_now()
            can_claim = (
                task.status == TaskStatus.OPEN
                or (
                    task.status == TaskStatus.CLAIMED
                    and (task.claimed_by == actor.actor_id or task.is_lease_expired(now))
                )
            )
            if task.version != expected_version or not can_claim:
                alts = self._alternative_open_tasks_locked(
                    actor.clinic_id, case_id, task_id, now
                )
                owner = task.claimed_by_name or task.claimed_by or task.completed_by or "another user"
                reason = (
                    f"Version conflict or active lease: task is '{task.status.value}' "
                    f"(owner={owner}, current_version={task.version}, "
                    f"expected_version={expected_version})."
                )
                return TaskMutationResult(
                    ok=False,
                    conflict=True,
                    reason=reason,
                    task=task.model_copy(deep=True),
                    alternative_open_tasks=alts,
                )

            task.status = TaskStatus.CLAIMED
            task.claimed_by = actor.actor_id
            task.claimed_by_name = actor.display_name
            task.lease_expires_at = now + timedelta(minutes=lease_minutes)
            task.version += 1
            task.updated_at = now

            self._append_event_locked(
                case=case,
                actor=actor,
                session_id=session_id,
                event_type="TASK_CLAIMED",
                summary=f"Claimed '{task.title}' (v{task.version}, lease {lease_minutes}m).",
                delta_payload={
                    "task_id": task.task_id,
                    "task_type": task.task_type.value,
                    "version": task.version,
                    "lease_expires_at": task.lease_expires_at.isoformat(),
                },
                agent_name=agent_name,
            )
            res = TaskMutationResult(
                ok=True,
                conflict=False,
                reason="Task claimed successfully.",
                task=task.model_copy(deep=True),
            )
            if idempotency_key:
                self._idempotency[(actor.clinic_id, _hash_key(idempotency_key))] = res
            return res

    async def renew_task_lease(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        task_id: str,
        expected_version: int,
        lease_minutes: int = 15,
    ) -> TaskMutationResult:
        lease_minutes = max(5, min(lease_minutes, 30))
        async with self._lock:
            case = self._require_case(actor.clinic_id, case_id)
            task = self._tasks[(actor.clinic_id, case_id)].get(task_id)
            if task is None:
                raise KeyError(f"Task '{task_id}' not found.")
            if (
                task.status != TaskStatus.CLAIMED
                or task.claimed_by != actor.actor_id
                or task.version != expected_version
            ):
                return TaskMutationResult(
                    ok=False,
                    conflict=True,
                    reason="Cannot renew lease: you do not hold the active lock or version is stale.",
                    task=task.model_copy(deep=True),
                )
            now = utc_now()
            task.lease_expires_at = now + timedelta(minutes=lease_minutes)
            task.version += 1
            task.updated_at = now
            self._append_event_locked(
                case=case,
                actor=actor,
                session_id=session_id,
                event_type="TASK_LEASE_RENEWED",
                summary=f"Renewed lease on '{task.title}' for {lease_minutes}m.",
                delta_payload={"task_id": task.task_id, "version": task.version},
            )
            return TaskMutationResult(
                ok=True,
                conflict=False,
                reason="Lease renewed.",
                task=task.model_copy(deep=True),
            )

    async def release_task_lease(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        task_id: str,
        expected_version: int,
        reason: str = "voluntary_handoff",
    ) -> TaskMutationResult:
        clean_reason, _ = sanitize_payload(reason)
        async with self._lock:
            case = self._require_case(actor.clinic_id, case_id)
            task = self._tasks[(actor.clinic_id, case_id)].get(task_id)
            if task is None:
                raise KeyError(f"Task '{task_id}' not found.")
            is_owner = task.claimed_by == actor.actor_id
            is_attorney = actor.role == ActorRole.SUPERVISING_ATTORNEY
            if task.version != expected_version or not (is_owner or is_attorney):
                return TaskMutationResult(
                    ok=False,
                    conflict=True,
                    reason="Cannot release lease: caller does not own task or version is stale.",
                    task=task.model_copy(deep=True),
                )
            now = utc_now()
            task.status = TaskStatus.OPEN
            task.claimed_by = None
            task.claimed_by_name = None
            task.lease_expires_at = None
            task.version += 1
            task.updated_at = now
            self._append_event_locked(
                case=case,
                actor=actor,
                session_id=session_id,
                event_type="TASK_RELEASED",
                summary=f"Released '{task.title}' back to open queue ({clean_reason}).",
                delta_payload={"task_id": task.task_id, "reason": clean_reason},
            )
            return TaskMutationResult(
                ok=True,
                conflict=False,
                reason="Task released to open queue.",
                task=task.model_copy(deep=True),
            )

    async def force_takeover_task(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        task_id: str,
        expected_version: int,
        reason: str,
        lease_minutes: int = 15,
    ) -> TaskMutationResult:
        if actor.role != ActorRole.SUPERVISING_ATTORNEY:
            raise SecurityPolicyError("Only supervising_attorney may force takeover an active lease.")
        if not reason or len(reason.strip()) < 5:
            raise ValueError("Force takeover requires a non-empty audit reason (>=5 chars).")
        clean_reason, _ = sanitize_payload(reason)
        lease_minutes = max(5, min(lease_minutes, 30))

        async with self._lock:
            case = self._require_case(actor.clinic_id, case_id)
            task = self._tasks[(actor.clinic_id, case_id)].get(task_id)
            if task is None:
                raise KeyError(f"Task '{task_id}' not found.")
            if task.version != expected_version or task.status == TaskStatus.COMPLETED:
                return TaskMutationResult(
                    ok=False,
                    conflict=True,
                    reason="Task version is stale or task is already completed.",
                    task=task.model_copy(deep=True),
                )
            prev_owner = task.claimed_by
            now = utc_now()
            task.status = TaskStatus.CLAIMED
            task.claimed_by = actor.actor_id
            task.claimed_by_name = actor.display_name
            task.lease_expires_at = now + timedelta(minutes=lease_minutes)
            task.version += 1
            task.updated_at = now
            self._append_event_locked(
                case=case,
                actor=actor,
                session_id=session_id,
                event_type="TASK_FORCE_TAKEOVER",
                summary=f"Attorney takeover of '{task.title}' from {prev_owner}: {clean_reason}",
                delta_payload={
                    "task_id": task.task_id,
                    "previous_owner": prev_owner,
                    "reason": clean_reason,
                },
            )
            return TaskMutationResult(
                ok=True,
                conflict=False,
                reason="Attorney takeover completed and audited.",
                task=task.model_copy(deep=True),
            )

    async def complete_task(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        task_id: str,
        expected_version: int,
        output_summary: dict[str, Any],
        evidence_refs: Optional[list[str]] = None,
        agent_name: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> TaskMutationResult:
        clean_output, _ = sanitize_payload(output_summary)
        clean_refs, _ = sanitize_payload(evidence_refs or [])
        async with self._lock:
            if idempotency_key:
                cached = self._idempotency.get((actor.clinic_id, _hash_key(idempotency_key)))
                if cached is not None:
                    return cached.model_copy(deep=True)

            case = self._require_case(actor.clinic_id, case_id)
            task = self._tasks[(actor.clinic_id, case_id)].get(task_id)
            if task is None:
                raise KeyError(f"Task '{task_id}' not found.")

            is_owner = task.status == TaskStatus.CLAIMED and task.claimed_by == actor.actor_id
            is_attorney = actor.role == ActorRole.SUPERVISING_ATTORNEY
            if task.version != expected_version or task.status == TaskStatus.COMPLETED or not (
                is_owner or is_attorney
            ):
                return TaskMutationResult(
                    ok=False,
                    conflict=True,
                    reason=(
                        "Cannot complete task: caller must hold the active claim with matching "
                        f"version (current_status={task.status.value}, current_version={task.version}, "
                        f"owner={task.claimed_by})."
                    ),
                    task=task.model_copy(deep=True),
                )

            now = utc_now()
            task.status = TaskStatus.COMPLETED
            task.completed_by = actor.actor_id
            task.completed_at = now
            task.lease_expires_at = None
            task.output_summary = clean_output
            task.evidence_refs = list(clean_refs)
            task.version += 1
            task.updated_at = now

            if case.status == CaseStatus.OPEN:
                case.status = CaseStatus.IN_REVIEW

            self._append_event_locked(
                case=case,
                actor=actor,
                session_id=session_id,
                event_type="TASK_COMPLETED",
                summary=f"Completed '{task.title}' (refs: {', '.join(clean_refs[:5]) or 'none'}).",
                delta_payload={
                    "task_id": task.task_id,
                    "task_type": task.task_type.value,
                    "evidence_refs": clean_refs,
                    "output_summary": clean_output,
                },
                agent_name=agent_name,
            )
            res = TaskMutationResult(
                ok=True,
                conflict=False,
                reason="Task marked completed.",
                task=task.model_copy(deep=True),
            )
            if idempotency_key:
                self._idempotency[(actor.clinic_id, _hash_key(idempotency_key))] = res
            return res

    async def append_note(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        note_type: NoteType,
        body: str,
        evidence_refs: Optional[list[str]] = None,
        provenance: Provenance = Provenance.AI_DRAFT,
        agent_name: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> CaseNote:
        clean_body, _ = sanitize_payload(body)
        clean_refs, _ = sanitize_payload(evidence_refs or [])
        async with self._lock:
            if idempotency_key:
                cached = self._idempotency.get((actor.clinic_id, _hash_key(idempotency_key)))
                if cached is not None:
                    return cached.model_copy(deep=True)

            case = self._require_case(actor.clinic_id, case_id)
            note = CaseNote(
                note_id=str(uuid.uuid4()),
                case_id=case_id,
                clinic_id=actor.clinic_id,
                author_id=actor.actor_id,
                author_name=actor.display_name,
                author_role=actor.role,
                agent_name=agent_name,
                note_type=note_type,
                body_redacted=clean_body[:2000],
                evidence_refs=list(clean_refs),
                provenance=provenance,
            )
            self._notes[(actor.clinic_id, case_id)].append(note)
            self._append_event_locked(
                case=case,
                actor=actor,
                session_id=session_id,
                event_type="NOTE_ADDED",
                summary=f"[{note_type.value}] {clean_body[:180]}",
                delta_payload={
                    "note_id": note.note_id,
                    "note_type": note_type.value,
                    "evidence_refs": clean_refs,
                    "provenance": provenance.value,
                },
                agent_name=agent_name,
            )
            if idempotency_key:
                self._idempotency[(actor.clinic_id, _hash_key(idempotency_key))] = note
            return note.model_copy(deep=True)

    async def save_brief_revision(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        brief_payload: dict[str, Any],
        submit_for_review: bool = False,
        agent_name: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> BriefRevision:
        clean_payload, _ = sanitize_payload(brief_payload)
        async with self._lock:
            if idempotency_key:
                cached = self._idempotency.get((actor.clinic_id, _hash_key(idempotency_key)))
                if cached is not None:
                    return cached.model_copy(deep=True)

            case = self._require_case(actor.clinic_id, case_id)
            briefs = self._briefs[(actor.clinic_id, case_id)]
            next_rev = max(briefs.keys(), default=0) + 1
            status = (
                BriefStatus.SUBMITTED_FOR_REVIEW
                if submit_for_review
                else BriefStatus.DRAFT
            )
            brief = BriefRevision(
                brief_id=str(uuid.uuid4()),
                case_id=case_id,
                clinic_id=actor.clinic_id,
                revision_num=next_rev,
                status=status,
                brief_payload=clean_payload,
                created_by=actor.actor_id,
                created_by_name=actor.display_name,
            )
            briefs[next_rev] = brief
            case.latest_brief_rev = next_rev
            if submit_for_review and case.status != CaseStatus.CLOSED:
                case.status = CaseStatus.READY_FOR_ATTORNEY
            self._append_event_locked(
                case=case,
                actor=actor,
                session_id=session_id,
                event_type="BRIEF_SAVED",
                summary=f"Saved Stabilization Brief rev #{next_rev} ({status.value}).",
                delta_payload={"brief_id": brief.brief_id, "revision_num": next_rev},
                agent_name=agent_name,
            )
            if idempotency_key:
                self._idempotency[(actor.clinic_id, _hash_key(idempotency_key))] = brief
            return brief.model_copy(deep=True)

    async def approve_brief_revision(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        revision_num: int,
    ) -> BriefRevision:
        if actor.role != ActorRole.SUPERVISING_ATTORNEY:
            raise SecurityPolicyError("Only supervising_attorney may approve a Stabilization Brief.")
        async with self._lock:
            case = self._require_case(actor.clinic_id, case_id)
            brief = self._briefs[(actor.clinic_id, case_id)].get(revision_num)
            if brief is None:
                raise KeyError(f"Brief revision #{revision_num} not found.")
            now = utc_now()
            brief.status = BriefStatus.ATTORNEY_APPROVED
            brief.approved_by = actor.actor_id
            brief.approved_at = now
            self._append_event_locked(
                case=case,
                actor=actor,
                session_id=session_id,
                event_type="BRIEF_APPROVED",
                summary=f"Attorney approved Stabilization Brief rev #{revision_num}.",
                delta_payload={"revision_num": revision_num, "approved_by": actor.actor_id},
            )
            return brief.model_copy(deep=True)

    async def update_case_status(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        expected_version: int,
        new_status: CaseStatus,
        reason: str = "",
    ) -> CaseRecord:
        if actor.role != ActorRole.SUPERVISING_ATTORNEY:
            raise SecurityPolicyError("Only supervising_attorney may change case lifecycle status.")
        clean_reason, _ = sanitize_payload(reason)
        async with self._lock:
            case = self._require_case(actor.clinic_id, case_id)
            if case.version != expected_version:
                raise ValueError(
                    f"OCC conflict: case is at version {case.version}, expected {expected_version}."
                )
            prev = case.status
            case.status = new_status
            case.version += 1
            self._append_event_locked(
                case=case,
                actor=actor,
                session_id=session_id,
                event_type="CASE_STATUS_CHANGED",
                summary=f"Case status {prev.value} -> {new_status.value} ({clean_reason}).",
                delta_payload={"from": prev.value, "to": new_status.value, "reason": clean_reason},
            )
            return case.model_copy(deep=True)

    async def get_coordination_digest(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        note_limit: int = 10,
        event_limit: int = 20,
        advance_cursor: bool = True,
    ) -> CoordinationDigest:
        async with self._lock:
            case = self._require_case(actor.clinic_id, case_id)
            cursor_key = (actor.clinic_id, case_id, actor.actor_id, session_id)
            last_seen = self._cursors.get(cursor_key, 0)

            all_events = self._events[(actor.clinic_id, case_id)]
            delta = [e.model_copy(deep=True) for e in all_events if e.event_seq > last_seen][
                -event_limit:
            ]
            notes = [n.model_copy(deep=True) for n in self._notes[(actor.clinic_id, case_id)]][
                -note_limit:
            ]
            tasks = sorted(
                (t.model_copy(deep=True) for t in self._tasks[(actor.clinic_id, case_id)].values()),
                key=lambda t: (t.priority, t.created_at),
            )
            briefs = self._briefs[(actor.clinic_id, case_id)]
            latest_brief = (
                briefs[max(briefs.keys())].model_copy(deep=True) if briefs else None
            )

            if advance_cursor and case.latest_event_seq > last_seen:
                self._cursors[cursor_key] = case.latest_event_seq

            return CoordinationDigest(
                case=case.model_copy(deep=True),
                tasks=tasks,
                recent_notes=notes,
                delta_events=delta,
                latest_brief=latest_brief,
                last_seen_event_seq=last_seen,
            )


# ---------------------------------------------------------------------------
# Cloud Firestore Transactional Implementation (Production / Hackathon MVP)
# ---------------------------------------------------------------------------


class FirestoreCaseStateStore(CaseStateStore):
    """Production Tier 2 store backed by Google Cloud Firestore async transactions."""

    def __init__(
        self,
        *,
        project: Optional[str] = None,
        database: str = "(default)",
        client: Optional[Any] = None,
    ) -> None:
        if client is not None:
            self._db = client
        else:
            from google.cloud import firestore

            self._db = firestore.AsyncClient(
                project=(
                    project
                    or os.environ.get("FIRESTORE_PROJECT_ID")
                    or os.environ.get("GCP_PROJECT_ID")
                    or os.environ.get("GOOGLE_CLOUD_PROJECT")
                ),
                database=database or os.environ.get("FIRESTORE_DATABASE", "(default)"),
            )

    def _clinic_ref(self, clinic_id: str) -> Any:
        return self._db.collection("clinics").document(clinic_id)

    def _case_ref(self, clinic_id: str, case_id: str) -> Any:
        return self._clinic_ref(clinic_id).collection("cases").document(case_id)

    def _task_ref(self, clinic_id: str, case_id: str, task_id: str) -> Any:
        return self._case_ref(clinic_id, case_id).collection("tasks").document(task_id)

    def _idem_ref(self, clinic_id: str, idempotency_key: str) -> Any:
        return (
            self._clinic_ref(clinic_id)
            .collection("idempotency")
            .document(_hash_key(idempotency_key))
        )

    async def _list_alternative_open_tasks(
        self, clinic_id: str, case_id: str, exclude_task_id: str, now: datetime
    ) -> list[dict[str, Any]]:
        tasks_col = self._case_ref(clinic_id, case_id).collection("tasks")
        alts: list[dict[str, Any]] = []
        async for snap in tasks_col.stream():
            if snap.id == exclude_task_id:
                continue
            t = IntakeTask.model_validate(snap.to_dict())
            if t.status == TaskStatus.OPEN or t.is_lease_expired(now):
                alts.append(
                    {
                        "task_id": t.task_id,
                        "task_type": t.task_type.value,
                        "title": t.title,
                        "priority": t.priority,
                        "version": t.version,
                    }
                )
        alts.sort(key=lambda x: (x["priority"], x["task_id"]))
        return alts[:5]

    async def open_or_find_case(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_code: str,
        metro_area: str,
        census_tract_geoid: str,
        block_address: str,
        hearing_deadline: Optional[datetime] = None,
        seed_default_tasks: bool = True,
        idempotency_key: Optional[str] = None,
    ) -> tuple[CaseRecord, list[IntakeTask], bool]:
        from google.cloud import firestore

        clean_block, _ = sanitize_payload(block_address)
        # Deterministic lookup index doc prevents duplicate case_codes under concurrent creates
        code_index_ref = (
            self._clinic_ref(actor.clinic_id)
            .collection("case_codes")
            .document(_hash_key(case_code))
        )
        transaction = self._db.transaction()

        @firestore.async_transactional
        async def _txn(txn: Any) -> tuple[CaseRecord, list[IntakeTask], bool]:
            idx_snap = await code_index_ref.get(transaction=txn)
            if idx_snap.exists:
                existing_case_id = idx_snap.to_dict()["case_id"]
                case_snap = await self._case_ref(actor.clinic_id, existing_case_id).get(
                    transaction=txn
                )
                return CaseRecord.model_validate(case_snap.to_dict()), [], False

            now = utc_now()
            case_id = str(uuid.uuid4())
            case_ref = self._case_ref(actor.clinic_id, case_id)
            seeded: list[IntakeTask] = []
            if seed_default_tasks:
                for ttype, title, prio in DEFAULT_SEED_TASKS:
                    t = IntakeTask(
                        task_id=str(uuid.uuid4()),
                        case_id=case_id,
                        clinic_id=actor.clinic_id,
                        task_type=ttype,
                        title=title,
                        priority=prio,
                        created_by=actor.actor_id,
                        created_at=now,
                        updated_at=now,
                    )
                    seeded.append(t)

            case = CaseRecord(
                case_id=case_id,
                clinic_id=actor.clinic_id,
                case_code=case_code,
                metro_area=metro_area,
                census_tract_geoid=census_tract_geoid,
                block_address=clean_block,
                hearing_deadline=_ensure_utc(hearing_deadline),
                status=CaseStatus.OPEN,
                version=1,
                latest_event_seq=1,
                created_by=actor.actor_id,
                updated_by=actor.actor_id,
                created_at=now,
                updated_at=now,
            )
            ev = CaseEvent(
                event_seq=1,
                event_id=str(uuid.uuid4()),
                case_id=case_id,
                clinic_id=actor.clinic_id,
                actor_id=actor.actor_id,
                actor_name=actor.display_name,
                actor_role=actor.role,
                session_id=session_id,
                event_type="CASE_OPENED",
                summary=f"Opened intake {case_code} ({clean_block}) with {len(seeded)} tasks.",
                delta_payload={"case_code": case_code, "seeded_tasks": len(seeded)},
                created_at=now,
            )

            txn.set(code_index_ref, {"case_id": case_id, "case_code": case_code, "created_at": now})
            txn.set(case_ref, _serialize_model(case))
            for t in seeded:
                txn.set(case_ref.collection("tasks").document(t.task_id), _serialize_model(t))
            txn.set(
                case_ref.collection("events").document(_format_event_doc_id(1)),
                _serialize_model(ev),
            )
            return case, seeded, True

        case, seeded, created = await _txn(transaction)
        if not created:
            seeded = await self.list_tasks(actor=actor, case_id=case.case_id)
        return case, seeded, created

    async def list_tasks(
        self,
        *,
        actor: ActorContext,
        case_id: Optional[str] = None,
        include_completed: bool = True,
    ) -> list[IntakeTask]:
        tasks: list[IntakeTask] = []
        if case_id:
            stream = self._case_ref(actor.clinic_id, case_id).collection("tasks").stream()
            async for snap in stream:
                tasks.append(IntakeTask.model_validate(snap.to_dict()))
        else:
            # Collection group query scoped strictly by clinic_id
            query = self._db.collection_group("tasks").where("clinic_id", "==", actor.clinic_id)
            async for snap in query.stream():
                tasks.append(IntakeTask.model_validate(snap.to_dict()))

        if not include_completed:
            tasks = [
                t for t in tasks if t.status not in (TaskStatus.COMPLETED, TaskStatus.CANCELLED)
            ]
        tasks.sort(key=lambda t: (t.priority, t.created_at))
        return tasks

    async def claim_task(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        task_id: str,
        expected_version: int,
        lease_minutes: int = 15,
        agent_name: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> TaskMutationResult:
        from google.cloud import firestore

        lease_minutes = max(5, min(lease_minutes, 30))
        case_ref = self._case_ref(actor.clinic_id, case_id)
        task_ref = self._task_ref(actor.clinic_id, case_id, task_id)
        idem_ref = self._idem_ref(actor.clinic_id, idempotency_key) if idempotency_key else None
        transaction = self._db.transaction()

        @firestore.async_transactional
        async def _txn(txn: Any) -> TaskMutationResult:
            if idem_ref is not None:
                idem_snap = await idem_ref.get(transaction=txn)
                if idem_snap.exists:
                    return TaskMutationResult.model_validate(idem_snap.to_dict()["result"])

            case_snap = await case_ref.get(transaction=txn)
            if not case_snap.exists:
                raise KeyError(f"Case '{case_id}' not found in clinic '{actor.clinic_id}'.")
            task_snap = await task_ref.get(transaction=txn)
            if not task_snap.exists:
                raise KeyError(f"Task '{task_id}' not found on case '{case_id}'.")

            case = CaseRecord.model_validate(case_snap.to_dict())
            task = IntakeTask.model_validate(task_snap.to_dict())
            now = utc_now()

            can_claim = (
                task.status == TaskStatus.OPEN
                or (
                    task.status == TaskStatus.CLAIMED
                    and (task.claimed_by == actor.actor_id or task.is_lease_expired(now))
                )
            )
            if task.version != expected_version or not can_claim:
                owner = task.claimed_by_name or task.claimed_by or task.completed_by or "another user"
                return TaskMutationResult(
                    ok=False,
                    conflict=True,
                    reason=(
                        f"Version conflict or active lease: task is '{task.status.value}' "
                        f"(owner={owner}, current_version={task.version}, "
                        f"expected_version={expected_version})."
                    ),
                    task=task,
                )

            task.status = TaskStatus.CLAIMED
            task.claimed_by = actor.actor_id
            task.claimed_by_name = actor.display_name
            task.lease_expires_at = now + timedelta(minutes=lease_minutes)
            task.version += 1
            task.updated_at = now

            next_seq = case.latest_event_seq + 1
            ev = CaseEvent(
                event_seq=next_seq,
                event_id=str(uuid.uuid4()),
                case_id=case_id,
                clinic_id=actor.clinic_id,
                actor_id=actor.actor_id,
                actor_name=actor.display_name,
                actor_role=actor.role,
                agent_name=agent_name,
                session_id=session_id,
                event_type="TASK_CLAIMED",
                summary=f"Claimed '{task.title}' (v{task.version}, lease {lease_minutes}m).",
                delta_payload={
                    "task_id": task.task_id,
                    "task_type": task.task_type.value,
                    "version": task.version,
                    "lease_expires_at": task.lease_expires_at.isoformat(),
                },
                created_at=now,
            )
            txn.set(task_ref, _serialize_model(task))
            txn.update(
                case_ref,
                {"latest_event_seq": next_seq, "updated_by": actor.actor_id, "updated_at": now},
            )
            txn.set(
                case_ref.collection("events").document(_format_event_doc_id(next_seq)),
                _serialize_model(ev),
            )
            res = TaskMutationResult(
                ok=True, conflict=False, reason="Task claimed successfully.", task=task
            )
            if idem_ref is not None:
                txn.set(
                    idem_ref,
                    {
                        "result": _serialize_model(res),
                        "created_at": now,
                        "expires_at": now + timedelta(hours=24),
                    },
                )
            return res

        res = await _txn(transaction)
        if res.conflict:
            res.alternative_open_tasks = await self._list_alternative_open_tasks(
                actor.clinic_id, case_id, task_id, utc_now()
            )
        return res

    async def renew_task_lease(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        task_id: str,
        expected_version: int,
        lease_minutes: int = 15,
    ) -> TaskMutationResult:
        from google.cloud import firestore

        lease_minutes = max(5, min(lease_minutes, 30))
        case_ref = self._case_ref(actor.clinic_id, case_id)
        task_ref = self._task_ref(actor.clinic_id, case_id, task_id)
        transaction = self._db.transaction()

        @firestore.async_transactional
        async def _txn(txn: Any) -> TaskMutationResult:
            case_snap = await case_ref.get(transaction=txn)
            task_snap = await task_ref.get(transaction=txn)
            if not case_snap.exists or not task_snap.exists:
                raise KeyError("Case or task not found.")
            case = CaseRecord.model_validate(case_snap.to_dict())
            task = IntakeTask.model_validate(task_snap.to_dict())
            if (
                task.status != TaskStatus.CLAIMED
                or task.claimed_by != actor.actor_id
                or task.version != expected_version
            ):
                return TaskMutationResult(
                    ok=False,
                    conflict=True,
                    reason="Cannot renew lease: you do not hold the active lock or version is stale.",
                    task=task,
                )
            now = utc_now()
            task.lease_expires_at = now + timedelta(minutes=lease_minutes)
            task.version += 1
            task.updated_at = now
            next_seq = case.latest_event_seq + 1
            ev = CaseEvent(
                event_seq=next_seq,
                event_id=str(uuid.uuid4()),
                case_id=case_id,
                clinic_id=actor.clinic_id,
                actor_id=actor.actor_id,
                actor_name=actor.display_name,
                actor_role=actor.role,
                session_id=session_id,
                event_type="TASK_LEASE_RENEWED",
                summary=f"Renewed lease on '{task.title}' for {lease_minutes}m.",
                delta_payload={"task_id": task.task_id, "version": task.version},
                created_at=now,
            )
            txn.set(task_ref, _serialize_model(task))
            txn.update(
                case_ref,
                {"latest_event_seq": next_seq, "updated_by": actor.actor_id, "updated_at": now},
            )
            txn.set(
                case_ref.collection("events").document(_format_event_doc_id(next_seq)),
                _serialize_model(ev),
            )
            return TaskMutationResult(ok=True, conflict=False, reason="Lease renewed.", task=task)

        return await _txn(transaction)

    async def release_task_lease(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        task_id: str,
        expected_version: int,
        reason: str = "voluntary_handoff",
    ) -> TaskMutationResult:
        from google.cloud import firestore

        clean_reason, _ = sanitize_payload(reason)
        case_ref = self._case_ref(actor.clinic_id, case_id)
        task_ref = self._task_ref(actor.clinic_id, case_id, task_id)
        transaction = self._db.transaction()

        @firestore.async_transactional
        async def _txn(txn: Any) -> TaskMutationResult:
            case_snap = await case_ref.get(transaction=txn)
            task_snap = await task_ref.get(transaction=txn)
            if not case_snap.exists or not task_snap.exists:
                raise KeyError("Case or task not found.")
            case = CaseRecord.model_validate(case_snap.to_dict())
            task = IntakeTask.model_validate(task_snap.to_dict())
            is_owner = task.claimed_by == actor.actor_id
            is_attorney = actor.role == ActorRole.SUPERVISING_ATTORNEY
            if task.version != expected_version or not (is_owner or is_attorney):
                return TaskMutationResult(
                    ok=False,
                    conflict=True,
                    reason="Cannot release lease: caller does not own task or version is stale.",
                    task=task,
                )
            now = utc_now()
            task.status = TaskStatus.OPEN
            task.claimed_by = None
            task.claimed_by_name = None
            task.lease_expires_at = None
            task.version += 1
            task.updated_at = now
            next_seq = case.latest_event_seq + 1
            ev = CaseEvent(
                event_seq=next_seq,
                event_id=str(uuid.uuid4()),
                case_id=case_id,
                clinic_id=actor.clinic_id,
                actor_id=actor.actor_id,
                actor_name=actor.display_name,
                actor_role=actor.role,
                session_id=session_id,
                event_type="TASK_RELEASED",
                summary=f"Released '{task.title}' back to open queue ({clean_reason}).",
                delta_payload={"task_id": task.task_id, "reason": clean_reason},
                created_at=now,
            )
            txn.set(task_ref, _serialize_model(task))
            txn.update(
                case_ref,
                {"latest_event_seq": next_seq, "updated_by": actor.actor_id, "updated_at": now},
            )
            txn.set(
                case_ref.collection("events").document(_format_event_doc_id(next_seq)),
                _serialize_model(ev),
            )
            return TaskMutationResult(
                ok=True, conflict=False, reason="Task released to open queue.", task=task
            )

        return await _txn(transaction)

    async def force_takeover_task(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        task_id: str,
        expected_version: int,
        reason: str,
        lease_minutes: int = 15,
    ) -> TaskMutationResult:
        from google.cloud import firestore

        if actor.role != ActorRole.SUPERVISING_ATTORNEY:
            raise SecurityPolicyError("Only supervising_attorney may force takeover an active lease.")
        if not reason or len(reason.strip()) < 5:
            raise ValueError("Force takeover requires a non-empty audit reason (>=5 chars).")
        clean_reason, _ = sanitize_payload(reason)
        lease_minutes = max(5, min(lease_minutes, 30))

        case_ref = self._case_ref(actor.clinic_id, case_id)
        task_ref = self._task_ref(actor.clinic_id, case_id, task_id)
        transaction = self._db.transaction()

        @firestore.async_transactional
        async def _txn(txn: Any) -> TaskMutationResult:
            case_snap = await case_ref.get(transaction=txn)
            task_snap = await task_ref.get(transaction=txn)
            if not case_snap.exists or not task_snap.exists:
                raise KeyError("Case or task not found.")
            case = CaseRecord.model_validate(case_snap.to_dict())
            task = IntakeTask.model_validate(task_snap.to_dict())
            if task.version != expected_version or task.status == TaskStatus.COMPLETED:
                return TaskMutationResult(
                    ok=False,
                    conflict=True,
                    reason="Task version is stale or task is already completed.",
                    task=task,
                )
            prev_owner = task.claimed_by
            now = utc_now()
            task.status = TaskStatus.CLAIMED
            task.claimed_by = actor.actor_id
            task.claimed_by_name = actor.display_name
            task.lease_expires_at = now + timedelta(minutes=lease_minutes)
            task.version += 1
            task.updated_at = now
            next_seq = case.latest_event_seq + 1
            ev = CaseEvent(
                event_seq=next_seq,
                event_id=str(uuid.uuid4()),
                case_id=case_id,
                clinic_id=actor.clinic_id,
                actor_id=actor.actor_id,
                actor_name=actor.display_name,
                actor_role=actor.role,
                session_id=session_id,
                event_type="TASK_FORCE_TAKEOVER",
                summary=f"Attorney takeover of '{task.title}' from {prev_owner}: {clean_reason}",
                delta_payload={
                    "task_id": task.task_id,
                    "previous_owner": prev_owner,
                    "reason": clean_reason,
                },
                created_at=now,
            )
            txn.set(task_ref, _serialize_model(task))
            txn.update(
                case_ref,
                {"latest_event_seq": next_seq, "updated_by": actor.actor_id, "updated_at": now},
            )
            txn.set(
                case_ref.collection("events").document(_format_event_doc_id(next_seq)),
                _serialize_model(ev),
            )
            return TaskMutationResult(
                ok=True, conflict=False, reason="Attorney takeover completed and audited.", task=task
            )

        return await _txn(transaction)

    async def complete_task(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        task_id: str,
        expected_version: int,
        output_summary: dict[str, Any],
        evidence_refs: Optional[list[str]] = None,
        agent_name: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> TaskMutationResult:
        from google.cloud import firestore

        clean_output, _ = sanitize_payload(output_summary)
        clean_refs, _ = sanitize_payload(evidence_refs or [])
        case_ref = self._case_ref(actor.clinic_id, case_id)
        task_ref = self._task_ref(actor.clinic_id, case_id, task_id)
        idem_ref = self._idem_ref(actor.clinic_id, idempotency_key) if idempotency_key else None
        transaction = self._db.transaction()

        @firestore.async_transactional
        async def _txn(txn: Any) -> TaskMutationResult:
            if idem_ref is not None:
                idem_snap = await idem_ref.get(transaction=txn)
                if idem_snap.exists:
                    return TaskMutationResult.model_validate(idem_snap.to_dict()["result"])

            case_snap = await case_ref.get(transaction=txn)
            task_snap = await task_ref.get(transaction=txn)
            if not case_snap.exists or not task_snap.exists:
                raise KeyError("Case or task not found.")

            case = CaseRecord.model_validate(case_snap.to_dict())
            task = IntakeTask.model_validate(task_snap.to_dict())
            is_owner = task.status == TaskStatus.CLAIMED and task.claimed_by == actor.actor_id
            is_attorney = actor.role == ActorRole.SUPERVISING_ATTORNEY
            if task.version != expected_version or task.status == TaskStatus.COMPLETED or not (
                is_owner or is_attorney
            ):
                return TaskMutationResult(
                    ok=False,
                    conflict=True,
                    reason=(
                        "Cannot complete task: caller must hold the active claim with matching "
                        f"version (current_status={task.status.value}, current_version={task.version})."
                    ),
                    task=task,
                )

            now = utc_now()
            task.status = TaskStatus.COMPLETED
            task.completed_by = actor.actor_id
            task.completed_at = now
            task.lease_expires_at = None
            task.output_summary = clean_output
            task.evidence_refs = list(clean_refs)
            task.version += 1
            task.updated_at = now

            next_seq = case.latest_event_seq + 1
            case_update: dict[str, Any] = {
                "latest_event_seq": next_seq,
                "updated_by": actor.actor_id,
                "updated_at": now,
            }
            if case.status == CaseStatus.OPEN:
                case_update["status"] = CaseStatus.IN_REVIEW.value

            ev = CaseEvent(
                event_seq=next_seq,
                event_id=str(uuid.uuid4()),
                case_id=case_id,
                clinic_id=actor.clinic_id,
                actor_id=actor.actor_id,
                actor_name=actor.display_name,
                actor_role=actor.role,
                agent_name=agent_name,
                session_id=session_id,
                event_type="TASK_COMPLETED",
                summary=f"Completed '{task.title}' (refs: {', '.join(clean_refs[:5]) or 'none'}).",
                delta_payload={
                    "task_id": task.task_id,
                    "task_type": task.task_type.value,
                    "evidence_refs": clean_refs,
                    "output_summary": clean_output,
                },
                created_at=now,
            )
            txn.set(task_ref, _serialize_model(task))
            txn.update(case_ref, case_update)
            txn.set(
                case_ref.collection("events").document(_format_event_doc_id(next_seq)),
                _serialize_model(ev),
            )
            res = TaskMutationResult(
                ok=True, conflict=False, reason="Task marked completed.", task=task
            )
            if idem_ref is not None:
                txn.set(
                    idem_ref,
                    {
                        "result": _serialize_model(res),
                        "created_at": now,
                        "expires_at": now + timedelta(hours=24),
                    },
                )
            return res

        return await _txn(transaction)

    async def append_note(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        note_type: NoteType,
        body: str,
        evidence_refs: Optional[list[str]] = None,
        provenance: Provenance = Provenance.AI_DRAFT,
        agent_name: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> CaseNote:
        from google.cloud import firestore

        clean_body, _ = sanitize_payload(body)
        clean_refs, _ = sanitize_payload(evidence_refs or [])
        case_ref = self._case_ref(actor.clinic_id, case_id)
        idem_ref = self._idem_ref(actor.clinic_id, idempotency_key) if idempotency_key else None
        transaction = self._db.transaction()

        @firestore.async_transactional
        async def _txn(txn: Any) -> CaseNote:
            if idem_ref is not None:
                idem_snap = await idem_ref.get(transaction=txn)
                if idem_snap.exists:
                    return CaseNote.model_validate(idem_snap.to_dict()["result"])

            case_snap = await case_ref.get(transaction=txn)
            if not case_snap.exists:
                raise KeyError(f"Case '{case_id}' not found in clinic '{actor.clinic_id}'.")
            case = CaseRecord.model_validate(case_snap.to_dict())
            now = utc_now()
            note = CaseNote(
                note_id=str(uuid.uuid4()),
                case_id=case_id,
                clinic_id=actor.clinic_id,
                author_id=actor.actor_id,
                author_name=actor.display_name,
                author_role=actor.role,
                agent_name=agent_name,
                note_type=note_type,
                body_redacted=clean_body[:2000],
                evidence_refs=list(clean_refs),
                provenance=provenance,
                created_at=now,
            )
            next_seq = case.latest_event_seq + 1
            ev = CaseEvent(
                event_seq=next_seq,
                event_id=str(uuid.uuid4()),
                case_id=case_id,
                clinic_id=actor.clinic_id,
                actor_id=actor.actor_id,
                actor_name=actor.display_name,
                actor_role=actor.role,
                agent_name=agent_name,
                session_id=session_id,
                event_type="NOTE_ADDED",
                summary=f"[{note_type.value}] {clean_body[:180]}",
                delta_payload={
                    "note_id": note.note_id,
                    "note_type": note_type.value,
                    "evidence_refs": clean_refs,
                    "provenance": provenance.value,
                },
                created_at=now,
            )
            txn.set(case_ref.collection("notes").document(note.note_id), _serialize_model(note))
            txn.update(
                case_ref,
                {"latest_event_seq": next_seq, "updated_by": actor.actor_id, "updated_at": now},
            )
            txn.set(
                case_ref.collection("events").document(_format_event_doc_id(next_seq)),
                _serialize_model(ev),
            )
            if idem_ref is not None:
                txn.set(
                    idem_ref,
                    {
                        "result": _serialize_model(note),
                        "created_at": now,
                        "expires_at": now + timedelta(hours=24),
                    },
                )
            return note

        return await _txn(transaction)

    async def save_brief_revision(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        brief_payload: dict[str, Any],
        submit_for_review: bool = False,
        agent_name: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> BriefRevision:
        from google.cloud import firestore

        clean_payload, _ = sanitize_payload(brief_payload)
        case_ref = self._case_ref(actor.clinic_id, case_id)
        idem_ref = self._idem_ref(actor.clinic_id, idempotency_key) if idempotency_key else None
        transaction = self._db.transaction()

        @firestore.async_transactional
        async def _txn(txn: Any) -> BriefRevision:
            if idem_ref is not None:
                idem_snap = await idem_ref.get(transaction=txn)
                if idem_snap.exists:
                    return BriefRevision.model_validate(idem_snap.to_dict()["result"])

            case_snap = await case_ref.get(transaction=txn)
            if not case_snap.exists:
                raise KeyError(f"Case '{case_id}' not found.")
            case = CaseRecord.model_validate(case_snap.to_dict())
            next_rev = case.latest_brief_rev + 1
            now = utc_now()
            status = (
                BriefStatus.SUBMITTED_FOR_REVIEW if submit_for_review else BriefStatus.DRAFT
            )
            brief = BriefRevision(
                brief_id=str(uuid.uuid4()),
                case_id=case_id,
                clinic_id=actor.clinic_id,
                revision_num=next_rev,
                status=status,
                brief_payload=clean_payload,
                created_by=actor.actor_id,
                created_by_name=actor.display_name,
                created_at=now,
            )
            next_seq = case.latest_event_seq + 1
            ev = CaseEvent(
                event_seq=next_seq,
                event_id=str(uuid.uuid4()),
                case_id=case_id,
                clinic_id=actor.clinic_id,
                actor_id=actor.actor_id,
                actor_name=actor.display_name,
                actor_role=actor.role,
                agent_name=agent_name,
                session_id=session_id,
                event_type="BRIEF_SAVED",
                summary=f"Saved Stabilization Brief rev #{next_rev} ({status.value}).",
                delta_payload={"brief_id": brief.brief_id, "revision_num": next_rev},
                created_at=now,
            )
            case_update: dict[str, Any] = {
                "latest_event_seq": next_seq,
                "latest_brief_rev": next_rev,
                "updated_by": actor.actor_id,
                "updated_at": now,
            }
            if submit_for_review and case.status != CaseStatus.CLOSED:
                case_update["status"] = CaseStatus.READY_FOR_ATTORNEY.value

            txn.set(
                case_ref.collection("briefs").document(f"{next_rev:06d}"),
                _serialize_model(brief),
            )
            txn.update(case_ref, case_update)
            txn.set(
                case_ref.collection("events").document(_format_event_doc_id(next_seq)),
                _serialize_model(ev),
            )
            if idem_ref is not None:
                txn.set(
                    idem_ref,
                    {
                        "result": _serialize_model(brief),
                        "created_at": now,
                        "expires_at": now + timedelta(hours=24),
                    },
                )
            return brief

        return await _txn(transaction)

    async def approve_brief_revision(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        revision_num: int,
    ) -> BriefRevision:
        from google.cloud import firestore

        if actor.role != ActorRole.SUPERVISING_ATTORNEY:
            raise SecurityPolicyError("Only supervising_attorney may approve a Stabilization Brief.")
        case_ref = self._case_ref(actor.clinic_id, case_id)
        brief_ref = case_ref.collection("briefs").document(f"{revision_num:06d}")
        transaction = self._db.transaction()

        @firestore.async_transactional
        async def _txn(txn: Any) -> BriefRevision:
            case_snap = await case_ref.get(transaction=txn)
            brief_snap = await brief_ref.get(transaction=txn)
            if not case_snap.exists or not brief_snap.exists:
                raise KeyError(f"Brief revision #{revision_num} not found.")
            case = CaseRecord.model_validate(case_snap.to_dict())
            brief = BriefRevision.model_validate(brief_snap.to_dict())
            now = utc_now()
            brief.status = BriefStatus.ATTORNEY_APPROVED
            brief.approved_by = actor.actor_id
            brief.approved_at = now
            next_seq = case.latest_event_seq + 1
            ev = CaseEvent(
                event_seq=next_seq,
                event_id=str(uuid.uuid4()),
                case_id=case_id,
                clinic_id=actor.clinic_id,
                actor_id=actor.actor_id,
                actor_name=actor.display_name,
                actor_role=actor.role,
                session_id=session_id,
                event_type="BRIEF_APPROVED",
                summary=f"Attorney approved Stabilization Brief rev #{revision_num}.",
                delta_payload={"revision_num": revision_num, "approved_by": actor.actor_id},
                created_at=now,
            )
            txn.set(brief_ref, _serialize_model(brief))
            txn.update(
                case_ref,
                {"latest_event_seq": next_seq, "updated_by": actor.actor_id, "updated_at": now},
            )
            txn.set(
                case_ref.collection("events").document(_format_event_doc_id(next_seq)),
                _serialize_model(ev),
            )
            return brief

        return await _txn(transaction)

    async def update_case_status(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        expected_version: int,
        new_status: CaseStatus,
        reason: str = "",
    ) -> CaseRecord:
        from google.cloud import firestore

        if actor.role != ActorRole.SUPERVISING_ATTORNEY:
            raise SecurityPolicyError("Only supervising_attorney may change case lifecycle status.")
        clean_reason, _ = sanitize_payload(reason)
        case_ref = self._case_ref(actor.clinic_id, case_id)
        transaction = self._db.transaction()

        @firestore.async_transactional
        async def _txn(txn: Any) -> CaseRecord:
            case_snap = await case_ref.get(transaction=txn)
            if not case_snap.exists:
                raise KeyError(f"Case '{case_id}' not found.")
            case = CaseRecord.model_validate(case_snap.to_dict())
            if case.version != expected_version:
                raise ValueError(
                    f"OCC conflict: case is at version {case.version}, expected {expected_version}."
                )
            prev = case.status
            now = utc_now()
            case.status = new_status
            case.version += 1
            case.latest_event_seq += 1
            case.updated_by = actor.actor_id
            case.updated_at = now
            ev = CaseEvent(
                event_seq=case.latest_event_seq,
                event_id=str(uuid.uuid4()),
                case_id=case_id,
                clinic_id=actor.clinic_id,
                actor_id=actor.actor_id,
                actor_name=actor.display_name,
                actor_role=actor.role,
                session_id=session_id,
                event_type="CASE_STATUS_CHANGED",
                summary=f"Case status {prev.value} -> {new_status.value} ({clean_reason}).",
                delta_payload={"from": prev.value, "to": new_status.value, "reason": clean_reason},
                created_at=now,
            )
            txn.update(
                case_ref,
                {
                    "status": new_status.value,
                    "version": case.version,
                    "latest_event_seq": case.latest_event_seq,
                    "updated_by": actor.actor_id,
                    "updated_at": now,
                },
            )
            txn.set(
                case_ref.collection("events").document(_format_event_doc_id(case.latest_event_seq)),
                _serialize_model(ev),
            )
            return case

        return await _txn(transaction)

    async def get_coordination_digest(
        self,
        *,
        actor: ActorContext,
        session_id: str,
        case_id: str,
        note_limit: int = 10,
        event_limit: int = 20,
        advance_cursor: bool = True,
    ) -> CoordinationDigest:
        from google.cloud import firestore

        case_ref = self._case_ref(actor.clinic_id, case_id)
        case_snap = await case_ref.get()
        if not case_snap.exists:
            raise KeyError(f"Case '{case_id}' not found in clinic '{actor.clinic_id}'.")
        case = CaseRecord.model_validate(case_snap.to_dict())

        cursor_doc_id = _hash_key(f"{actor.actor_id}:{session_id}")
        cursor_ref = case_ref.collection("cursors").document(cursor_doc_id)
        cursor_snap = await cursor_ref.get()
        last_seen = int(cursor_snap.to_dict().get("last_seen_event_seq", 0)) if cursor_snap.exists else 0

        # Tasks
        tasks = await self.list_tasks(actor=actor, case_id=case_id)

        # Recent notes (bounded)
        notes: list[CaseNote] = []
        notes_q = (
            case_ref.collection("notes")
            .order_by("created_at", direction=firestore.Query.DESCENDING)
            .limit(note_limit)
        )
        async for snap in notes_q.stream():
            notes.append(CaseNote.model_validate(snap.to_dict()))
        notes.reverse()

        # Delta events since caller's last turn
        delta_events: list[CaseEvent] = []
        ev_q = (
            case_ref.collection("events")
            .where("event_seq", ">", last_seen)
            .order_by("event_seq", direction=firestore.Query.ASCENDING)
            .limit(event_limit)
        )
        async for snap in ev_q.stream():
            delta_events.append(CaseEvent.model_validate(snap.to_dict()))

        # Latest brief revision
        latest_brief: Optional[BriefRevision] = None
        brief_q = (
            case_ref.collection("briefs")
            .order_by("revision_num", direction=firestore.Query.DESCENDING)
            .limit(1)
        )
        async for snap in brief_q.stream():
            latest_brief = BriefRevision.model_validate(snap.to_dict())

        if advance_cursor and case.latest_event_seq > last_seen:
            await cursor_ref.set(
                {
                    "user_id": actor.actor_id,
                    "session_id": session_id,
                    "last_seen_event_seq": case.latest_event_seq,
                    "updated_at": utc_now(),
                }
            )

        return CoordinationDigest(
            case=case,
            tasks=tasks,
            recent_notes=notes,
            delta_events=delta_events,
            latest_brief=latest_brief,
            last_seen_event_seq=last_seen,
        )


def build_case_state_store(backend: Optional[str] = None) -> CaseStateStore:
    """Factory selecting Firestore (default when configured) or in-memory local double."""
    chosen = (backend or os.environ.get("SESSION_STATE_BACKEND", "")).strip().lower()
    if chosen == "memory":
        return InMemoryCaseStateStore()
    if (
        chosen == "firestore"
        or os.environ.get("FIRESTORE_PROJECT_ID")
        or os.environ.get("GCP_PROJECT_ID")
        or os.environ.get("GOOGLE_CLOUD_PROJECT")
    ):
        return FirestoreCaseStateStore()
    return InMemoryCaseStateStore()
