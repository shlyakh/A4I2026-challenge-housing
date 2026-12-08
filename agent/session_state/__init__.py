"""Multi-agent Firestore session state & collaborative intake coordination package.

Quick 3-line integration into any ADK agent (e.g. `housing_navigator` or `relief_agent`):

    from session_state import (
        COORDINATION_SYSTEM_INSTRUCTION,
        build_case_state_store,
        build_security_callbacks,
        get_coordination_tools,
    )

    state_store = build_case_state_store()
    before_agent_cb, before_tool_cb = build_security_callbacks(state_store)
    root_agent = LlmAgent(
        ...,
        instruction=my_instruction + "\\n\\n" + COORDINATION_SYSTEM_INSTRUCTION,
        tools=[*my_tools, *get_coordination_tools()],
        before_agent_callback=before_agent_cb,
        before_tool_callback=before_tool_cb,
    )
"""

from .auth import (
    FirestoreStaffDirectory,
    InMemoryStaffDirectory,
    StaffDirectory,
    authenticate_request,
)
from .callbacks import build_security_callbacks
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
)
from .runner_helpers import (
    actor_from_request_headers,
    build_coordinated_runner,
    inject_actor_into_state_delta,
)
from .security import (
    COORDINATION_SYSTEM_INSTRUCTION,
    SecurityPolicyError,
    check_tool_permission,
    extract_actor_from_headers,
    sanitize_payload,
    scrub_pii,
)
from .store import (
    CaseStateStore,
    FirestoreCaseStateStore,
    InMemoryCaseStateStore,
    build_case_state_store,
)
from .tools import (
    append_case_note,
    approve_brief_revision,
    claim_intake_task,
    complete_intake_task,
    force_takeover_task,
    get_case_coordination_digest,
    get_coordination_tools,
    list_open_intake_tasks,
    open_or_find_intake_case,
    release_task_lease,
    renew_task_lease,
    save_brief_revision,
    set_default_state_store,
    update_case_status,
)

__all__ = [
    "ActorContext",
    "ActorRole",
    "BriefRevision",
    "BriefStatus",
    "COORDINATION_SYSTEM_INSTRUCTION",
    "CaseEvent",
    "CaseNote",
    "CaseRecord",
    "CaseStateStore",
    "CaseStatus",
    "CoordinationDigest",
    "FirestoreCaseStateStore",
    "FirestoreStaffDirectory",
    "InMemoryCaseStateStore",
    "InMemoryStaffDirectory",
    "IntakeTask",
    "NoteType",
    "Provenance",
    "SecurityPolicyError",
    "StaffDirectory",
    "TaskMutationResult",
    "TaskStatus",
    "TaskType",
    "actor_from_request_headers",
    "append_case_note",
    "approve_brief_revision",
    "authenticate_request",
    "build_case_state_store",
    "build_coordinated_runner",
    "build_security_callbacks",
    "check_tool_permission",
    "claim_intake_task",
    "complete_intake_task",
    "extract_actor_from_headers",
    "force_takeover_task",
    "get_case_coordination_digest",
    "get_coordination_tools",
    "inject_actor_into_state_delta",
    "list_open_intake_tasks",
    "open_or_find_intake_case",
    "release_task_lease",
    "renew_task_lease",
    "sanitize_payload",
    "save_brief_revision",
    "scrub_pii",
    "set_default_state_store",
    "update_case_status",
]
