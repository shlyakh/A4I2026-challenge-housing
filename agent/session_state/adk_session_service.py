"""Tier 1 ADK SessionService backed by Google Cloud Firestore.

Stores private per-user conversation sessions, event histories, and scoped state:
- `adk_apps/{app_name}/app_state/global`          -> `app:*` state keys
- `adk_apps/{app_name}/users/{user_id}/meta/state` -> `user:*` state keys
- `adk_apps/{app_name}/users/{user_id}/sessions/{session_id}` -> session doc + state
- `adk_apps/{app_name}/users/{user_id}/sessions/{session_id}/events/{idx}` -> ADK events

IMPORTANT:
- `temp:*` keys (including `temp:actor`, `temp:state_store`, `temp:case_digest_xml`)
  are NEVER persisted to Firestore.
- Shared multi-paralegal case coordination does NOT live here — it lives in Tier 2
  (`FirestoreCaseStateStore`) so concurrent paralegals never overwrite each other.
"""

from __future__ import annotations

import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from google.adk.events import Event
from google.adk.sessions import (
    BaseSessionService,
    InMemorySessionService,
    Session,
    VertexAiSessionService,
)
from google.adk.sessions.base_session_service import (
    GetSessionConfig,
    ListSessionsResponse,
)


def _split_state_by_scope(
    state: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Partition state keys into (app_delta, user_delta, session_delta), dropping temp:*."""
    app_delta: dict[str, Any] = {}
    user_delta: dict[str, Any] = {}
    session_delta: dict[str, Any] = {}
    for k, v in state.items():
        if k.startswith("temp:"):
            continue
        if k.startswith("app:"):
            app_delta[k[len("app:") :]] = v
        elif k.startswith("user:"):
            user_delta[k[len("user:") :]] = v
        else:
            session_delta[k] = v
    return app_delta, user_delta, session_delta


def _merge_scoped_state(
    app_state: dict[str, Any],
    user_state: dict[str, Any],
    session_state: dict[str, Any],
) -> dict[str, Any]:
    merged: dict[str, Any] = dict(session_state)
    for k, v in app_state.items():
        merged[f"app:{k}"] = v
    for k, v in user_state.items():
        merged[f"user:{k}"] = v
    return merged


class FirestoreSessionService(BaseSessionService):
    """ADK BaseSessionService implementation backed by Firestore AsyncClient."""

    def __init__(
        self,
        *,
        project: Optional[str] = None,
        database: str = "(default)",
        collection_root: str = "adk_apps",
        client: Optional[Any] = None,
    ) -> None:
        super().__init__()
        self._root = collection_root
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

    def _app_ref(self, app_name: str) -> Any:
        return self._db.collection(self._root).document(app_name)

    def _app_state_ref(self, app_name: str) -> Any:
        return self._app_ref(app_name).collection("app_state").document("global")

    def _user_state_ref(self, app_name: str, user_id: str) -> Any:
        return (
            self._app_ref(app_name)
            .collection("users")
            .document(user_id)
            .collection("meta")
            .document("state")
        )

    def _session_ref(self, app_name: str, user_id: str, session_id: str) -> Any:
        return (
            self._app_ref(app_name)
            .collection("users")
            .document(user_id)
            .collection("sessions")
            .document(session_id)
        )

    async def create_session(
        self,
        *,
        app_name: str,
        user_id: str,
        state: Optional[dict[str, Any]] = None,
        session_id: Optional[str] = None,
    ) -> Session:
        sid = session_id or str(uuid.uuid4())
        now = time.time()
        app_delta, user_delta, session_delta = _split_state_by_scope(state or {})

        if app_delta:
            await self._app_state_ref(app_name).set(app_delta, merge=True)
        if user_delta:
            await self._user_state_ref(app_name, user_id).set(user_delta, merge=True)

        ttl_days = int(os.environ.get("ADK_SESSION_TTL_DAYS", "30"))
        expires_at = datetime.now(timezone.utc) + timedelta(days=ttl_days)
        await self._session_ref(app_name, user_id, sid).set(
            {
                "id": sid,
                "app_name": app_name,
                "user_id": user_id,
                "state": session_delta,
                "event_count": 0,
                "last_update_time": now,
                "expires_at": expires_at,
            }
        )

        app_snap = await self._app_state_ref(app_name).get()
        user_snap = await self._user_state_ref(app_name, user_id).get()
        merged = _merge_scoped_state(
            app_snap.to_dict() if app_snap.exists else {},
            user_snap.to_dict() if user_snap.exists else {},
            session_delta,
        )
        return Session(
            id=sid,
            app_name=app_name,
            user_id=user_id,
            state=merged,
            events=[],
            last_update_time=now,
        )

    async def get_session(
        self,
        *,
        app_name: str,
        user_id: str,
        session_id: str,
        config: Optional[GetSessionConfig] = None,
    ) -> Optional[Session]:
        from google.cloud import firestore

        sess_ref = self._session_ref(app_name, user_id, session_id)
        snap = await sess_ref.get()
        if not snap.exists:
            return None
        data = snap.to_dict()

        app_snap = await self._app_state_ref(app_name).get()
        user_snap = await self._user_state_ref(app_name, user_id).get()
        merged = _merge_scoped_state(
            app_snap.to_dict() if app_snap.exists else {},
            user_snap.to_dict() if user_snap.exists else {},
            data.get("state", {}),
        )

        events_q = sess_ref.collection("events").order_by(
            "seq", direction=firestore.Query.ASCENDING
        )
        raw_events: list[Event] = []
        async for ev_snap in events_q.stream():
            ev_dict = ev_snap.to_dict()
            ev = Event.model_validate(ev_dict["payload"])
            if config and config.after_timestamp is not None:
                if getattr(ev, "timestamp", 0) < config.after_timestamp:
                    continue
            raw_events.append(ev)

        if config and config.num_recent_events is not None:
            raw_events = raw_events[-config.num_recent_events :]

        return Session(
            id=session_id,
            app_name=app_name,
            user_id=user_id,
            state=merged,
            events=raw_events,
            last_update_time=float(data.get("last_update_time", 0.0)),
        )

    async def list_sessions(
        self, *, app_name: str, user_id: Optional[str] = None
    ) -> ListSessionsResponse:
        sessions: list[Session] = []
        if user_id is not None:
            sessions_col = (
                self._app_ref(app_name)
                .collection("users")
                .document(user_id)
                .collection("sessions")
            )
            async for snap in sessions_col.stream():
                data = snap.to_dict()
                sessions.append(
                    Session(
                        id=data["id"],
                        app_name=app_name,
                        user_id=user_id,
                        state=data.get("state", {}),
                        events=[],
                        last_update_time=float(data.get("last_update_time", 0.0)),
                    )
                )
        else:
            users_col = self._app_ref(app_name).collection("users")
            async for user_snap in users_col.stream():
                uid = user_snap.id
                async for snap in user_snap.reference.collection("sessions").stream():
                    data = snap.to_dict()
                    sessions.append(
                        Session(
                            id=data["id"],
                            app_name=app_name,
                            user_id=uid,
                            state=data.get("state", {}),
                            events=[],
                            last_update_time=float(data.get("last_update_time", 0.0)),
                        )
                    )
        return ListSessionsResponse(sessions=sessions)

    async def delete_session(
        self, *, app_name: str, user_id: str, session_id: str
    ) -> None:
        sess_ref = self._session_ref(app_name, user_id, session_id)
        async for ev_snap in sess_ref.collection("events").stream():
            await ev_snap.reference.delete()
        await sess_ref.delete()

    async def append_event(self, session: Session, event: Event) -> Event:
        from google.cloud import firestore

        if getattr(event, "partial", False):
            return event

        await super().append_event(session=session, event=event)
        now = time.time()
        session.last_update_time = now

        state_delta = (
            dict(event.actions.state_delta)
            if event.actions and event.actions.state_delta
            else {}
        )
        app_delta, user_delta, session_delta = _split_state_by_scope(state_delta)

        sess_ref = self._session_ref(session.app_name, session.user_id, session.id)
        event_ref = sess_ref.collection("events").document(event.id)
        payload = event.model_dump(mode="json")

        @firestore.async_transactional
        async def persist(transaction):
            stored = await sess_ref.get(transaction=transaction)
            if not stored.exists:
                raise ValueError("Cannot append to a missing session.")
            saved_event = await event_ref.get(transaction=transaction)
            if saved_event.exists:
                return

            session_data = stored.to_dict()
            seq = session_data.get("event_count", 0) + 1
            transaction.set(
                event_ref,
                {
                    "seq": seq,
                    "payload": payload,
                    "created_at": now,
                    "expires_at": session_data.get("expires_at"),
                },
            )
            if app_delta:
                transaction.set(self._app_state_ref(session.app_name), app_delta, merge=True)
            if user_delta:
                transaction.set(
                    self._user_state_ref(session.app_name, session.user_id), user_delta, merge=True
                )
            update_doc: dict[str, Any] = {"last_update_time": now, "event_count": seq}
            for k, v in session_delta.items():
                update_doc[f"state.{k}"] = v
            transaction.update(sess_ref, update_doc)

        await persist(self._db.transaction())
        return event


def build_session_service(backend: Optional[str] = None) -> BaseSessionService:
    """Select Tier 1 ADK SessionService (`firestore`, `vertex`, or `memory`)."""
    chosen = (backend or os.environ.get("ADK_SESSION_BACKEND", "")).strip().lower()
    if chosen == "memory":
        return InMemorySessionService()
    if chosen == "vertex":
        project = os.environ.get("GCP_PROJECT_ID") or os.environ["GOOGLE_CLOUD_PROJECT"]
        return VertexAiSessionService(
            project=project,
            location=os.environ.get("GCP_REGION", "us-central1"),
        )
    if (
        chosen == "firestore"
        or os.environ.get("FIRESTORE_PROJECT_ID")
        or os.environ.get("GCP_PROJECT_ID")
        or os.environ.get("GOOGLE_CLOUD_PROJECT")
    ):
        return FirestoreSessionService()
    return InMemorySessionService()
