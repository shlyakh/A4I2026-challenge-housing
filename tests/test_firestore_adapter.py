"""End-to-end tests exercising the real FirestoreCaseStateStore & FirestoreSessionService
code paths against an in-process fake AsyncClient + AsyncTransaction engine.

This verifies:
- Every `@firestore.async_transactional` flow in `FirestoreCaseStateStore`
- Concurrent 3-paralegal claims with optimistic transaction conflict detection
- Idempotency ledger deduplication + 24h `expires_at` TTL fields
- Brief revisions + subsequent task/note writes on the same case
- `FirestoreSessionService` Tier 1 lifecycle (`create_session`, `get_session`,
  `list_sessions`, `append_event`, `delete_session`, `expires_at` TTL, `temp:*` stripping)
- `FirestoreStaffDirectory` authoritative role lookup & deactivated account blocking
"""

from __future__ import annotations

import asyncio
import copy
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator, Optional

import pytest
from google.adk.events import Event, EventActions
from google.adk.sessions.base_session_service import GetSessionConfig
from google.api_core import exceptions as gcp_exceptions
from google.cloud import firestore
from google.genai import types as genai_types

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend"))

from session_state import (
    ActorContext,
    ActorRole,
    CaseStatus,
    FirestoreCaseStateStore,
    FirestoreStaffDirectory,
    NoteType,
    Provenance,
    SecurityPolicyError,
)
from session_state.adk_session_service import FirestoreSessionService


# ---------------------------------------------------------------------------
# Faithful In-Process Fake Async Firestore Engine (Supports Transactions & Queries)
# ---------------------------------------------------------------------------


class _FakeSnapshot:
    def __init__(self, ref: "_FakeDocRef", data: Optional[dict[str, Any]]) -> None:
        self.reference = ref
        self.id = ref.id
        self._data = copy.deepcopy(data) if data is not None else None

    @property
    def exists(self) -> bool:
        return self._data is not None

    def to_dict(self) -> Optional[dict[str, Any]]:
        return copy.deepcopy(self._data) if self._data is not None else None


class _FakeTransaction:
    """Implements the exact `_AsyncTransactional` contract with optimistic read-set validation."""

    def __init__(self, db: "_FakeAsyncFirestore") -> None:
        self._db = db
        self._max_attempts = 5
        self._read_only = False
        self._id: Optional[bytes] = None
        self._read_versions: dict[str, int] = {}
        self._pending_ops: list[tuple[str, str, dict[str, Any], bool]] = []

    def _clean_up(self) -> None:
        self._id = None
        self._read_versions.clear()
        self._pending_ops.clear()

    async def _begin(self, retry_id: Optional[bytes] = None) -> None:
        self._id = retry_id or b"fake-txn"

    async def _rollback(self) -> None:
        self._clean_up()

    def record_read(self, path: str) -> None:
        if path not in self._read_versions:
            self._read_versions[path] = self._db._versions.get(path, 0)

    def set(self, ref: "_FakeDocRef", data: dict[str, Any], merge: bool = False) -> None:
        self._pending_ops.append(("set", ref.path, copy.deepcopy(data), merge))

    def update(self, ref: "_FakeDocRef", data: dict[str, Any]) -> None:
        self._pending_ops.append(("update", ref.path, copy.deepcopy(data), False))

    async def _commit(self) -> None:
        async with self._db._commit_lock:
            # Optimistic concurrency check matching Firestore server semantics
            for path, seen_ver in self._read_versions.items():
                if self._db._versions.get(path, 0) != seen_ver:
                    raise gcp_exceptions.Aborted(f"Transaction conflict on '{path}'")

            for op, path, data, merge in self._pending_ops:
                if op == "set":
                    self._db._write_doc(path, data, merge=merge)
                elif op == "update":
                    self._db._update_doc(path, data)
            self._clean_up()


class _FakeQuery:
    def __init__(
        self,
        db: "_FakeAsyncFirestore",
        prefix: Optional[str],
        collection_group: Optional[str] = None,
        filters: Optional[list[tuple[str, str, Any]]] = None,
        order_field: Optional[str] = None,
        order_dir: Any = firestore.Query.ASCENDING,
        limit_n: Optional[int] = None,
    ) -> None:
        self._db = db
        self._prefix = prefix
        self._group = collection_group
        self._filters = list(filters or [])
        self._order_field = order_field
        self._order_dir = order_dir
        self._limit = limit_n

    def where(self, field: str, op: str, value: Any) -> "_FakeQuery":
        return _FakeQuery(
            self._db,
            self._prefix,
            self._group,
            self._filters + [(field, op, value)],
            self._order_field,
            self._order_dir,
            self._limit,
        )

    def order_by(self, field: str, direction: Any = firestore.Query.ASCENDING) -> "_FakeQuery":
        return _FakeQuery(
            self._db,
            self._prefix,
            self._group,
            self._filters,
            field,
            direction,
            self._limit,
        )

    def limit(self, n: int) -> "_FakeQuery":
        return _FakeQuery(
            self._db,
            self._prefix,
            self._group,
            self._filters,
            self._order_field,
            self._order_dir,
            n,
        )

    def _matches(self, data: dict[str, Any]) -> bool:
        for field, op, val in self._filters:
            cur = data.get(field)
            if op == "==" and cur != val:
                return False
            if op == ">" and not (cur is not None and cur > val):
                return False
        return True

    async def stream(self) -> AsyncIterator[_FakeSnapshot]:
        matched: list[tuple[str, dict[str, Any]]] = []
        for path, doc in list(self._db._docs.items()):
            parts = path.split("/")
            if self._prefix is not None:
                prefix_parts = self._prefix.split("/")
                if len(parts) != len(prefix_parts) + 1 or parts[:-1] != prefix_parts:
                    continue
            elif self._group is not None:
                if len(parts) < 2 or parts[-2] != self._group:
                    continue
            if self._matches(doc):
                matched.append((path, doc))

        if self._order_field:
            reverse = self._order_dir == firestore.Query.DESCENDING
            matched.sort(key=lambda item: item[1].get(self._order_field), reverse=reverse)
        if self._limit is not None:
            matched = matched[: self._limit]

        for path, doc in matched:
            yield _FakeSnapshot(_FakeDocRef(self._db, path), doc)


class _FakeCollectionRef(_FakeQuery):
    def __init__(self, db: "_FakeAsyncFirestore", path: str) -> None:
        super().__init__(db, prefix=path)
        self.path = path

    def document(self, doc_id: str) -> "_FakeDocRef":
        return _FakeDocRef(self._db, f"{self.path}/{doc_id}")

    async def stream(self) -> AsyncIterator[_FakeSnapshot]:
        # Include synthetic parent docs (e.g. `users/{uid}`) if subcollections exist beneath them
        seen: set[str] = set()
        async for snap in super().stream():
            seen.add(snap.reference.path)
            yield snap
        prefix_parts = self.path.split("/")
        for path in list(self._db._docs.keys()):
            parts = path.split("/")
            if len(parts) > len(prefix_parts) + 1 and parts[: len(prefix_parts)] == prefix_parts:
                doc_path = "/".join(parts[: len(prefix_parts) + 1])
                if doc_path not in seen:
                    seen.add(doc_path)
                    yield _FakeSnapshot(_FakeDocRef(self._db, doc_path), {})


class _FakeDocRef:
    def __init__(self, db: "_FakeAsyncFirestore", path: str) -> None:
        self._db = db
        self.path = path
        self.id = path.split("/")[-1]

    def collection(self, name: str) -> _FakeCollectionRef:
        return _FakeCollectionRef(self._db, f"{self.path}/{name}")

    async def get(self, transaction: Optional[_FakeTransaction] = None) -> _FakeSnapshot:
        if transaction is not None:
            transaction.record_read(self.path)
            await asyncio.sleep(0)  # Yield control so concurrent transactions interleave
        return _FakeSnapshot(self, self._db._docs.get(self.path))

    async def set(self, data: dict[str, Any], merge: bool = False) -> None:
        async with self._db._commit_lock:
            self._db._write_doc(self.path, data, merge=merge)

    async def update(self, data: dict[str, Any]) -> None:
        async with self._db._commit_lock:
            self._db._update_doc(self.path, data)

    async def delete(self) -> None:
        async with self._db._commit_lock:
            self._db._docs.pop(self.path, None)
            self._db._versions[self.path] = self._db._versions.get(self.path, 0) + 1


class _FakeAsyncFirestore:
    def __init__(self) -> None:
        self._docs: dict[str, dict[str, Any]] = {}
        self._versions: dict[str, int] = {}
        self._commit_lock = asyncio.Lock()

    def collection(self, name: str) -> _FakeCollectionRef:
        return _FakeCollectionRef(self, name)

    def collection_group(self, name: str) -> _FakeQuery:
        return _FakeQuery(self, prefix=None, collection_group=name)

    def transaction(self) -> _FakeTransaction:
        return _FakeTransaction(self)

    def _write_doc(self, path: str, data: dict[str, Any], merge: bool = False) -> None:
        if merge and path in self._docs:
            merged = copy.deepcopy(self._docs[path])
            merged.update(copy.deepcopy(data))
            self._docs[path] = merged
        else:
            self._docs[path] = copy.deepcopy(data)
        self._versions[path] = self._versions.get(path, 0) + 1

    def _update_doc(self, path: str, updates: dict[str, Any]) -> None:
        if path not in self._docs:
            raise KeyError(f"Document '{path}' does not exist for update.")
        doc = copy.deepcopy(self._docs[path])
        for k, v in updates.items():
            if "." in k:
                top, nested = k.split(".", 1)
                doc.setdefault(top, {})[nested] = copy.deepcopy(v)
            else:
                doc[k] = copy.deepcopy(v)
        self._docs[path] = doc
        self._versions[path] = self._versions.get(path, 0) + 1


# ---------------------------------------------------------------------------
# Tests Against the Real FirestoreCaseStateStore & FirestoreSessionService
# ---------------------------------------------------------------------------


def _actors() -> tuple[ActorContext, ActorContext, ActorContext, ActorContext]:
    return (
        ActorContext(actor_id="u_maya", display_name="Maya Lin", role=ActorRole.PARALEGAL, clinic_id="clinic_nyc"),
        ActorContext(actor_id="u_devon", display_name="Devon Ortiz", role=ActorRole.PARALEGAL, clinic_id="clinic_nyc"),
        ActorContext(actor_id="u_sofia", display_name="Sofia Patel", role=ActorRole.PARALEGAL, clinic_id="clinic_nyc"),
        ActorContext(actor_id="u_priya", display_name="Priya Nair", role=ActorRole.SUPERVISING_ATTORNEY, clinic_id="clinic_nyc"),
    )


def test_firestore_case_state_store_full_transactional_lifecycle() -> None:
    """Exercise every FirestoreCaseStateStore method through real async transactions."""

    async def _run() -> None:
        fake_db = _FakeAsyncFirestore()
        store = FirestoreCaseStateStore(client=fake_db)
        maya, devon, sofia, priya = _actors()

        # 1. Open intake case + verify duplicate case_code returns existing case
        case, tasks, created = await store.open_or_find_case(
            actor=maya,
            session_id="s_maya",
            case_code="CASE-NYC-FS-01",
            metro_area="New York",
            census_tract_geoid="36061014401",
            block_address="400 Block East 84 Street",
        )
        assert created is True and len(tasks) == 4
        case_again, tasks_again, created_again = await store.open_or_find_case(
            actor=devon,
            session_id="s_devon",
            case_code="CASE-NYC-FS-01",
            metro_area="New York",
            census_tract_geoid="36061014401",
            block_address="400 Block East 84 Street",
        )
        assert created_again is False and case_again.case_id == case.case_id
        assert len(tasks_again) == 4

        # 2. 3-paralegal concurrent Firestore transaction race on task[0]
        t0 = tasks[0]
        r1, r2, r3 = await asyncio.gather(
            store.claim_task(
                actor=maya, session_id="s_maya", case_id=case.case_id,
                task_id=t0.task_id, expected_version=1, idempotency_key="fs-claim-maya",
            ),
            store.claim_task(
                actor=devon, session_id="s_devon", case_id=case.case_id,
                task_id=t0.task_id, expected_version=1, idempotency_key="fs-claim-devon",
            ),
            store.claim_task(
                actor=sofia, session_id="s_sofia", case_id=case.case_id,
                task_id=t0.task_id, expected_version=1, idempotency_key="fs-claim-sofia",
            ),
        )
        winners = [r for r in (r1, r2, r3) if r.ok]
        losers = [r for r in (r1, r2, r3) if r.conflict]
        assert len(winners) == 1 and len(losers) == 2
        assert all(len(l.alternative_open_tasks) == 3 for l in losers)

        winner_actor = maya if r1.ok else (devon if r2.ok else sofia)
        winner_idem = "fs-claim-maya" if r1.ok else ("fs-claim-devon" if r2.ok else "fs-claim-sofia")

        # Confirm idempotency doc includes Firestore TTL `expires_at`
        idem_docs = [v for k, v in fake_db._docs.items() if "/idempotency/" in k]
        assert len(idem_docs) == 1
        assert isinstance(idem_docs[0]["expires_at"], datetime)

        # Replay winner's claim with same idempotency_key -> idempotent cache hit
        replay = await store.claim_task(
            actor=winner_actor, session_id="s_replay", case_id=case.case_id,
            task_id=t0.task_id, expected_version=1, idempotency_key=winner_idem,
        )
        assert replay.ok and replay.task.version == 2

        # 3. Renew lease -> Release lease -> Re-claim -> Attorney takeover -> Complete
        renewed = await store.renew_task_lease(
            actor=winner_actor, session_id="s_win", case_id=case.case_id,
            task_id=t0.task_id, expected_version=2, lease_minutes=20,
        )
        assert renewed.ok and renewed.task.version == 3

        released = await store.release_task_lease(
            actor=winner_actor, session_id="s_win", case_id=case.case_id,
            task_id=t0.task_id, expected_version=3, reason="shift_change",
        )
        assert released.ok and released.task.version == 4

        reclaimed = await store.claim_task(
            actor=devon, session_id="s_devon", case_id=case.case_id,
            task_id=t0.task_id, expected_version=4,
        )
        assert reclaimed.ok and reclaimed.task.version == 5

        taken = await store.force_takeover_task(
            actor=priya, session_id="s_priya", case_id=case.case_id,
            task_id=t0.task_id, expected_version=5, reason="Hearing in 2 hours; attorney finishing",
        )
        assert taken.ok and taken.task.version == 6

        # 4. Save Brief Rev #1 FIRST, then append note & complete task AFTERWARD!
        # (Regression guard: verifies `latest_brief_rev` on the case doc never breaks subsequent txns)
        brief1 = await store.save_brief_revision(
            actor=devon,
            session_id="s_devon",
            case_id=case.case_id,
            brief_payload={"statutes": ["STAT-NY-01"], "relief_programs": ["BUL-NY-02"]},
            submit_for_review=True,
            idempotency_key="fs-brief-1",
        )
        assert brief1.revision_num == 1

        note = await store.append_note(
            actor=maya,
            session_id="s_maya",
            case_id=case.case_id,
            note_type=NoteType.DECOY_EXCLUSION,
            body="Excluded DECOY-NEWY-02 commercial boiler; tenant phone 212-555-0144 redacted.",
            evidence_refs=["DECOY-NEWY-02"],
            provenance=Provenance.HUMAN_VERIFIED,
            idempotency_key="fs-note-1",
        )
        assert "212-555-0144" not in note.body_redacted

        completed = await store.complete_task(
            actor=priya,
            session_id="s_priya",
            case_id=case.case_id,
            task_id=t0.task_id,
            expected_version=6,
            output_summary={"verified": True},
            evidence_refs=["NYC-19346102"],
            idempotency_key="fs-complete-1",
        )
        assert completed.ok and completed.task.version == 7

        # 5. Attorney approves brief & updates case status
        approved = await store.approve_brief_revision(
            actor=priya, session_id="s_priya", case_id=case.case_id, revision_num=1
        )
        assert approved.approved_by == "u_priya"

        updated_case = await store.update_case_status(
            actor=priya,
            session_id="s_priya",
            case_id=case.case_id,
            expected_version=1,
            new_status=CaseStatus.READY_FOR_ATTORNEY,
            reason="Ready for Monday 9am hearing",
        )
        assert updated_case.status == CaseStatus.READY_FOR_ATTORNEY
        assert updated_case.version == 2

        # 6. Clinic-wide collection group task list & digest with cursor advancement
        clinic_tasks = await store.list_tasks(actor=maya, case_id=None, include_completed=False)
        assert len(clinic_tasks) == 3  # 1 completed, 3 remaining open

        digest1 = await store.get_coordination_digest(
            actor=priya, session_id="s_priya_digest", case_id=case.case_id
        )
        assert digest1.latest_brief is not None and digest1.latest_brief.revision_num == 1
        assert len(digest1.recent_notes) == 1
        assert len(digest1.delta_events) >= 7
        assert "CASE-NYC-FS-01" in digest1.to_delimited_xml()

        # Second call with no new events -> 0 delta events
        digest2 = await store.get_coordination_digest(
            actor=priya, session_id="s_priya_digest", case_id=case.case_id
        )
        assert len(digest2.delta_events) == 0

    asyncio.run(_run())


def test_firestore_session_service_and_staff_directory() -> None:
    """Exercise Tier 1 FirestoreSessionService & FirestoreStaffDirectory end-to-end."""

    async def _run() -> None:
        fake_db = _FakeAsyncFirestore()
        svc = FirestoreSessionService(client=fake_db)

        # 1. Create session with mixed state scopes (temp:* must be dropped!)
        sess = await svc.create_session(
            app_name="a4i_housing_navigator",
            user_id="u_maya",
            state={
                "active_case_id": "case-99",
                "user:metro_default": "New York",
                "app:banner": "Intake Open",
                "temp:actor": "NEVER_PERSIST",
            },
        )
        assert "temp:actor" not in sess.state
        assert sess.state["active_case_id"] == "case-99"
        assert sess.state["user:metro_default"] == "New York"
        assert sess.state["app:banner"] == "Intake Open"

        # Confirm Firestore TTL `expires_at` exists on session doc & `temp:actor` absent
        raw_sess_doc = fake_db._docs[
            f"adk_apps/a4i_housing_navigator/users/u_maya/sessions/{sess.id}"
        ]
        assert isinstance(raw_sess_doc["expires_at"], datetime)
        assert "temp:actor" not in raw_sess_doc["state"]

        # 2. Append ADK Event with state deltas
        ev = Event(
            author="housing_stability_navigator",
            content=genai_types.Content(
                role="model",
                parts=[genai_types.Part.from_text(text="Found 2 open 311 records.")],
            ),
            actions=EventActions(
                state_delta={
                    "last_tool": "find_block_evidence",
                    "user:last_case": "CASE-NYC-FS-01",
                    "temp:case_digest_xml": "<ephemeral/>",
                }
            ),
        )
        await svc.append_event(sess, ev)

        # 3. Fetch session back with GetSessionConfig
        loaded = await svc.get_session(
            app_name="a4i_housing_navigator",
            user_id="u_maya",
            session_id=sess.id,
            config=GetSessionConfig(num_recent_events=5),
        )
        assert loaded is not None
        assert len(loaded.events) == 1
        assert loaded.state["last_tool"] == "find_block_evidence"
        assert loaded.state["user:last_case"] == "CASE-NYC-FS-01"
        assert "temp:case_digest_xml" not in loaded.state

        # 4. List sessions (both single-user and all-users) & delete session
        resp_user = await svc.list_sessions(app_name="a4i_housing_navigator", user_id="u_maya")
        assert len(resp_user.sessions) == 1
        resp_all = await svc.list_sessions(app_name="a4i_housing_navigator", user_id=None)
        assert len(resp_all.sessions) == 1

        await svc.delete_session(
            app_name="a4i_housing_navigator", user_id="u_maya", session_id=sess.id
        )
        assert (
            await svc.get_session(
                app_name="a4i_housing_navigator", user_id="u_maya", session_id=sess.id
            )
            is None
        )

        # 5. FirestoreStaffDirectory active vs deactivated lookup
        await fake_db.collection("staff_directory").document("uid_active").set(
            {"clinic_id": "clinic_nyc", "role": "paralegal", "display_name": "Maya Lin", "active": True}
        )
        await fake_db.collection("staff_directory").document("uid_inactive").set(
            {"clinic_id": "clinic_nyc", "role": "paralegal", "active": False}
        )
        directory = FirestoreStaffDirectory(client=fake_db)
        rec = await directory.lookup("uid_active")
        assert rec is not None and rec["role"] == "paralegal"
        assert await directory.lookup("uid_missing") is None
        with pytest.raises(SecurityPolicyError):
            await directory.lookup("uid_inactive")

    asyncio.run(_run())
