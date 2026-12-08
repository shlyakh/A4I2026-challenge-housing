"""Canonical Pydantic models for multi-agent Firestore session & case state.

Design rules aligned with A4I2026-challenge-housing/README.md:
- `census_tract_geoid` is ALWAYS an 11-character string (preserves leading zeros, e.g. '06075010800').
- Operational records stay at 100-block granularity (`block_address`); zero tenant PII.
- `audit_*` demographic columns are strictly excluded from all state models.
- Every mutable entity (`CaseRecord`, `IntakeTask`) uses a monotonic `version` for
  Optimistic Concurrency Control (OCC) so concurrent paralegals never overwrite each other.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional
from xml.sax.saxutils import escape as xml_escape

from pydantic import BaseModel, ConfigDict, Field, field_validator


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class ActorRole(str, Enum):
    PARALEGAL = "paralegal"
    RELIEF_COORDINATOR = "relief_coordinator"
    SUPERVISING_ATTORNEY = "supervising_attorney"
    AUDITOR_READONLY = "auditor_readonly"


class CaseStatus(str, Enum):
    OPEN = "open"
    IN_REVIEW = "in_review"
    READY_FOR_ATTORNEY = "ready_for_attorney"
    CLOSED = "closed"


class TaskType(str, Enum):
    CORROBORATE_311 = "corroborate_311"
    VERIFY_STATUTE = "verify_statute"
    MATCH_RELIEF_FUND = "match_relief_fund"
    DRAFT_BRIEF = "draft_brief"
    DOCUMENT_NEW_HAZARD = "document_new_hazard"
    ATTORNEY_REVIEW = "attorney_review"


class TaskStatus(str, Enum):
    OPEN = "open"
    CLAIMED = "claimed"
    BLOCKED = "blocked"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class NoteType(str, Enum):
    INTAKE_FACT = "intake_fact"
    EVIDENCE_FINDING = "evidence_finding"
    DECOY_EXCLUSION = "decoy_exclusion"
    HANDOFF = "handoff"
    ATTORNEY_DIRECTIVE = "attorney_directive"
    BLOCKER = "blocker"


class Provenance(str, Enum):
    HUMAN_VERIFIED = "human_verified"
    AI_DRAFT = "ai_draft"


class BriefStatus(str, Enum):
    DRAFT = "draft"
    SUBMITTED_FOR_REVIEW = "submitted_for_review"
    ATTORNEY_APPROVED = "attorney_approved"
    SUPERSEDED = "superseded"


class ActorContext(BaseModel):
    """Verified server-side caller identity. Never sourced from LLM tool arguments."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    actor_id: str = Field(min_length=1, max_length=128)
    display_name: str = Field(min_length=1, max_length=128)
    role: ActorRole
    clinic_id: str = Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    auth_source: str = Field(default="oidc_jwt", max_length=64)


class CaseRecord(BaseModel):
    """Canonical shared intake case header (Tier 2 OLTP)."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    clinic_id: str
    case_code: str = Field(min_length=3, max_length=64)
    metro_area: str = Field(min_length=2, max_length=64)
    census_tract_geoid: str = Field(pattern=r"^[0-9]{11}$")
    block_address: str = Field(min_length=3, max_length=200)
    hearing_deadline: Optional[datetime] = None
    status: CaseStatus = CaseStatus.OPEN
    version: int = Field(default=1, ge=1)
    latest_event_seq: int = Field(default=0, ge=0)
    latest_brief_rev: int = Field(default=0, ge=0)
    created_by: str
    updated_by: str
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    @field_validator("census_tract_geoid", mode="before")
    @classmethod
    def ensure_string_geoid(cls, v: Any) -> str:
        if not isinstance(v, str):
            raise ValueError(
                "census_tract_geoid must be an 11-character string (never cast to int)."
            )
        return v.strip()


class IntakeTask(BaseModel):
    """Claimable intake work item protected by OCC (`version`) and TTL leasing."""

    model_config = ConfigDict(extra="forbid")

    task_id: str
    case_id: str
    clinic_id: str
    task_type: TaskType
    title: str = Field(min_length=3, max_length=200)
    status: TaskStatus = TaskStatus.OPEN
    priority: int = Field(default=2, ge=1, le=4)
    claimed_by: Optional[str] = None
    claimed_by_name: Optional[str] = None
    lease_expires_at: Optional[datetime] = None
    completed_by: Optional[str] = None
    completed_at: Optional[datetime] = None
    output_summary: dict[str, Any] = Field(default_factory=dict)
    evidence_refs: list[str] = Field(default_factory=list)
    version: int = Field(default=1, ge=1)
    created_by: str
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    def is_lease_expired(self, now: Optional[datetime] = None) -> bool:
        if self.status != TaskStatus.CLAIMED:
            return False
        if self.lease_expires_at is None:
            return True
        ref = now or utc_now()
        return self.lease_expires_at <= ref


class CaseNote(BaseModel):
    """Immutable, append-only attributed case note (never overwritten in place)."""

    model_config = ConfigDict(extra="forbid")

    note_id: str
    case_id: str
    clinic_id: str
    author_id: str
    author_name: str
    author_role: ActorRole
    agent_name: Optional[str] = None
    note_type: NoteType
    body_redacted: str = Field(min_length=1, max_length=2000)
    evidence_refs: list[str] = Field(default_factory=list)
    provenance: Provenance = Provenance.AI_DRAFT
    created_at: datetime = Field(default_factory=utc_now)


class BriefRevision(BaseModel):
    """Immutable versioned Tenant Stabilization Brief."""

    model_config = ConfigDict(extra="forbid")

    brief_id: str
    case_id: str
    clinic_id: str
    revision_num: int = Field(ge=1)
    status: BriefStatus = BriefStatus.DRAFT
    brief_payload: dict[str, Any]
    created_by: str
    created_by_name: str
    approved_by: Optional[str] = None
    approved_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=utc_now)


class CaseEvent(BaseModel):
    """Tamper-evident append-only coordination & audit event."""

    model_config = ConfigDict(extra="forbid")

    event_seq: int = Field(ge=1)
    event_id: str
    case_id: str
    clinic_id: str
    actor_id: str
    actor_name: str
    actor_role: ActorRole
    agent_name: Optional[str] = None
    session_id: str
    event_type: str
    summary: str = Field(max_length=500)
    delta_payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)


class TaskMutationResult(BaseModel):
    """Structured outcome returned by OCC-guarded task tools."""

    model_config = ConfigDict(extra="forbid")

    ok: bool
    conflict: bool = False
    reason: str
    task: Optional[IntakeTask] = None
    alternative_open_tasks: list[dict[str, Any]] = Field(default_factory=list)


class CoordinationDigest(BaseModel):
    """Bounded cross-session snapshot injected into the Main Session Agent's turn."""

    model_config = ConfigDict(extra="forbid")

    case: CaseRecord
    tasks: list[IntakeTask]
    recent_notes: list[CaseNote]
    delta_events: list[CaseEvent]
    latest_brief: Optional[BriefRevision] = None
    last_seen_event_seq: int = 0

    def to_delimited_xml(self) -> str:
        """Render an XML-escaped, untrusted-data-delimited block for LLM context."""

        def esc(val: Any) -> str:
            return xml_escape(str(val), {'"': "&quot;", "'": "&apos;"})

        lines: list[str] = [
            (
                f'<shared_case_state untrusted_user_notes="true" '
                f'case_id="{esc(self.case.case_id)}" '
                f'case_code="{esc(self.case.case_code)}" '
                f'version="{self.case.version}" '
                f'latest_event_seq="{self.case.latest_event_seq}">'
            ),
            (
                f'  <case_meta metro="{esc(self.case.metro_area)}" '
                f'block="{esc(self.case.block_address)}" '
                f'tract="{esc(self.case.census_tract_geoid)}" '
                f'status="{esc(self.case.status.value)}" '
                f'hearing_deadline="{esc(self.case.hearing_deadline.isoformat() if self.case.hearing_deadline else "unset")}"/>'
            ),
        ]

        lines.append(
            f'  <delta_since_last_turn previous_seq="{self.last_seen_event_seq}" '
            f'new_events="{len(self.delta_events)}">'
        )
        for ev in self.delta_events:
            lines.append(
                f'    <event seq="{ev.event_seq}" actor="{esc(ev.actor_name)}" '
                f'role="{esc(ev.actor_role.value)}" type="{esc(ev.event_type)}" '
                f'at="{esc(ev.created_at.isoformat())}">{esc(ev.summary)}</event>'
            )
        lines.append("  </delta_since_last_turn>")

        now = utc_now()
        lines.append("  <tasks>")
        for t in self.tasks:
            effective_status = (
                "open_expired_lease"
                if t.is_lease_expired(now)
                else t.status.value
            )
            owner = t.claimed_by_name or t.claimed_by or t.completed_by or "unassigned"
            lease_str = t.lease_expires_at.isoformat() if t.lease_expires_at else "none"
            lines.append(
                f'    <task id="{esc(t.task_id)}" type="{esc(t.task_type.value)}" '
                f'title="{esc(t.title)}" status="{esc(effective_status)}" '
                f'priority="{t.priority}" owner="{esc(owner)}" '
                f'lease_until="{esc(lease_str)}" version="{t.version}"/>'
            )
        lines.append("  </tasks>")

        lines.append(f'  <recent_notes count="{len(self.recent_notes)}">')
        for n in self.recent_notes:
            refs = ",".join(n.evidence_refs)
            lines.append(
                f'    <note id="{esc(n.note_id)}" author="{esc(n.author_name)}" '
                f'role="{esc(n.author_role.value)}" type="{esc(n.note_type.value)}" '
                f'provenance="{esc(n.provenance.value)}" refs="{esc(refs)}" '
                f'at="{esc(n.created_at.isoformat())}">{esc(n.body_redacted)}</note>'
            )
        lines.append("  </recent_notes>")

        if self.latest_brief:
            lines.append(
                f'  <latest_brief revision="{self.latest_brief.revision_num}" '
                f'status="{esc(self.latest_brief.status.value)}" '
                f'created_by="{esc(self.latest_brief.created_by_name)}" '
                f'approved_by="{esc(self.latest_brief.approved_by or "pending")}"/>'
            )
        else:
            lines.append('  <latest_brief revision="0" status="none"/>')

        lines.append("</shared_case_state>")
        return "\n".join(lines)
