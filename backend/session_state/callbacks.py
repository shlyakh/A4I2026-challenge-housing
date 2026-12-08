"""ADK lifecycle callbacks enforcing zero-trust auth, RBAC, PII scrubbing, and auto-hydration.

Drop directly onto any `LlmAgent`:
    before_agent_cb, before_tool_cb = build_security_callbacks(state_store)
    root_agent = LlmAgent(
        ...,
        tools=[..., *get_coordination_tools()],
        before_agent_callback=before_agent_cb,
        before_tool_callback=before_tool_cb,
    )
"""

from __future__ import annotations

import os
from typing import Any, Callable, Optional

from .models import ActorContext, ActorRole
from .security import (
    ROLE_TOOL_ALLOWLIST,
    SecurityPolicyError,
    check_tool_permission,
    sanitize_payload,
)
from .store import CaseStateStore

_ALL_COORDINATION_TOOLS: set[str] = set().union(*ROLE_TOOL_ALLOWLIST.values())


def _resolve_actor(state: dict[str, Any]) -> Optional[ActorContext]:
    raw = state.get("temp:actor")
    if isinstance(raw, ActorContext):
        return raw
    if isinstance(raw, dict):
        return ActorContext.model_validate(raw)

    # Local `adk web` convenience fallback — strictly opt-in via env var
    if os.environ.get("SESSION_STATE_ALLOW_DEV_FALLBACK", "false").lower() == "true":
        actor = ActorContext(
            actor_id=os.environ.get("DEV_ACTOR_ID", "paralegal_local"),
            display_name=os.environ.get("DEV_ACTOR_NAME", "Local Paralegal"),
            role=ActorRole(os.environ.get("DEV_ACTOR_ROLE", ActorRole.PARALEGAL.value)),
            clinic_id=os.environ.get("DEV_CLINIC_ID", "clinic_demo"),
            auth_source="dev_fallback",
        )
        state["temp:actor"] = actor
        return actor
    return None


def build_security_callbacks(
    state_store: CaseStateStore,
) -> tuple[Callable[..., Any], Callable[..., Any]]:
    """Return `(before_agent_callback, before_tool_callback)` bound to `state_store`."""

    async def before_agent_callback(callback_context: Any) -> Optional[Any]:
        state = callback_context.state
        state["temp:state_store"] = state_store

        actor = _resolve_actor(state)
        active_case_id = state.get("active_case_id")
        if actor is not None and active_case_id:
            session_id = getattr(getattr(callback_context, "session", None), "id", "unknown")
            try:
                digest = await state_store.get_coordination_digest(
                    actor=actor,
                    session_id=str(session_id),
                    case_id=str(active_case_id),
                    advance_cursor=False,  # Explicit digest tool advances watermark
                )
                state["temp:case_digest_xml"] = digest.to_delimited_xml()
            except KeyError:
                # Active case may have been archived or belongs to another clinic
                state.pop("active_case_id", None)
        return None

    async def before_tool_callback(
        tool: Any, args: dict[str, Any], tool_context: Any
    ) -> Optional[dict[str, Any]]:
        tool_name = getattr(tool, "name", str(tool))
        state = tool_context.state
        state["temp:state_store"] = state_store

        # Only enforce coordination RBAC on coordination tools; still scrub PII & audit_* globally
        actor = _resolve_actor(state)
        if tool_name in _ALL_COORDINATION_TOOLS:
            if actor is None:
                return {
                    "error": "UNAUTHENTICATED",
                    "message": "Verified server-side actor identity is required.",
                }
            try:
                check_tool_permission(actor, tool_name)
            except SecurityPolicyError as exc:
                return {"error": "FORBIDDEN", "message": str(exc)}

        # Reject audit_* demographic keys and scrub PII in-place for all string arguments
        try:
            sanitized, redactions = sanitize_payload(args)
        except SecurityPolicyError as exc:
            return {"error": "POLICY_VIOLATION", "message": str(exc)}

        if isinstance(sanitized, dict):
            args.clear()
            args.update(sanitized)
        if redactions:
            state["temp:last_pii_redactions"] = redactions
        return None

    return before_agent_callback, before_tool_callback
