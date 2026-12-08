"""Runner & HTTP edge helpers for wiring verified identity into ADK invocations."""

from __future__ import annotations

from typing import Any, Mapping, Optional

from .models import ActorContext
from .security import extract_actor_from_headers
from .store import CaseStateStore, build_case_state_store


def inject_actor_into_state_delta(
    actor: ActorContext,
    state_store: Optional[CaseStateStore] = None,
) -> dict[str, Any]:
    """Create the ephemeral `temp:*` state delta injected on each Cloud Run request."""
    delta: dict[str, Any] = {"temp:actor": actor}
    if state_store is not None:
        delta["temp:state_store"] = state_store
    return delta


def actor_from_request_headers(
    headers: Mapping[str, str],
    *,
    allow_dev_headers: Optional[bool] = None,
) -> ActorContext:
    """Thin convenience wrapper for FastAPI / Cloud Run middleware."""
    return extract_actor_from_headers(headers, allow_dev_headers=allow_dev_headers)


def build_coordinated_runner(
    *,
    root_agent: Any,
    app_name: str = "a4i_housing_navigator",
    session_backend: Optional[str] = None,
    state_backend: Optional[str] = None,
) -> tuple[Any, CaseStateStore]:
    """Instantiate an ADK Runner paired with Tier 1 SessionService and Tier 2 CaseStateStore."""
    from google.adk.runners import Runner

    from .adk_session_service import build_session_service

    session_service = build_session_service(session_backend)
    state_store = build_case_state_store(state_backend)
    runner = Runner(
        app_name=app_name,
        agent=root_agent,
        session_service=session_service,
    )
    return runner, state_store
