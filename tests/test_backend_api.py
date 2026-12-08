"""End-to-end verification tests for the production FastAPI backend, auth, and ADK gateway."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any, AsyncGenerator

import httpx
import pytest
from google.adk.agents import BaseAgent
from google.adk.events import Event
from google.adk.sessions import InMemorySessionService
from google.genai import types as genai_types

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend"))

from session_state import InMemoryCaseStateStore, InMemoryStaffDirectory, SecurityPolicyError
from session_state.auth import _actor_from_claims
from session_state.server import create_app


def _dev_headers(
    actor_id: str,
    name: str,
    role: str = "paralegal",
    clinic_id: str = "clinic_nyc",
) -> dict[str, str]:
    return {
        "X-Dev-Actor-Id": actor_id,
        "X-Dev-Actor-Name": name,
        "X-Dev-Actor-Role": role,
        "X-Dev-Clinic-Id": clinic_id,
    }


def _make_client(app: Any) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver")


def test_health_and_unauthenticated_rejection() -> None:
    async def _run() -> None:
        app = create_app(
            state_store=InMemoryCaseStateStore(),
            session_service=InMemorySessionService(),
            allow_dev_headers=False,
        )
        async with _make_client(app) as client:
            r = await client.get("/healthz")
            assert r.status_code == 200
            assert r.json()["status"] == "ok"
            assert r.json()["agent_wired"] is False

            r_ready = await client.get("/readyz")
            assert r_ready.status_code == 200 and r_ready.json()["ready"] is True

            # Unauthenticated call rejected with 401
            r_unauth = await client.get("/api/v1/tasks")
            assert r_unauth.status_code == 401

            # Dev headers rejected when allow_dev_headers=False
            r_spoof = await client.get(
                "/api/v1/tasks",
                headers=_dev_headers("u1", "Spoof", role="supervising_attorney"),
            )
            assert r_spoof.status_code == 401

    asyncio.run(_run())


def test_http_three_paralegal_race_and_full_intake_workflow() -> None:
    async def _run() -> None:
        app = create_app(
            state_store=InMemoryCaseStateStore(),
            session_service=InMemorySessionService(),
            allow_dev_headers=True,
        )
        maya = _dev_headers("u_maya", "Maya Lin", "paralegal", "clinic_sf")
        devon = _dev_headers("u_devon", "Devon Ortiz", "paralegal", "clinic_sf")
        sofia = _dev_headers("u_sofia", "Sofia Patel", "paralegal", "clinic_sf")
        priya = _dev_headers("u_priya", "Priya Nair", "supervising_attorney", "clinic_sf")
        outsider = _dev_headers("u_other", "Other Clinic", "paralegal", "clinic_other")

        async with _make_client(app) as client:
            # 1. Open intake case with leading-zero SF tract GEOID
            r_open = await client.post(
                "/api/v1/cases",
                headers=maya,
                json={
                    "case_code": "CASE-SF-2026-0901",
                    "metro_area": "San Francisco",
                    "census_tract_geoid": "06075010800",
                    "block_address": "400 Block Eddy Street",
                    "session_id": "sess_maya",
                },
            )
            assert r_open.status_code == 200
            case_data = r_open.json()
            assert case_data["created_new"] is True
            assert case_data["case"]["census_tract_geoid"] == "06075010800"
            case_id = case_data["case"]["case_id"]
            tasks = case_data["tasks"]
            assert len(tasks) == 4
            target_task = tasks[0]

            # 2. 3 paralegals simultaneously race over HTTP to claim the same task
            claim_payload = {"expected_version": 1, "lease_minutes": 15}
            r1, r2, r3 = await asyncio.gather(
                client.post(
                    f"/api/v1/cases/{case_id}/tasks/{target_task['task_id']}/claim",
                    headers=maya,
                    json={**claim_payload, "session_id": "sess_maya"},
                ),
                client.post(
                    f"/api/v1/cases/{case_id}/tasks/{target_task['task_id']}/claim",
                    headers=devon,
                    json={**claim_payload, "session_id": "sess_devon"},
                ),
                client.post(
                    f"/api/v1/cases/{case_id}/tasks/{target_task['task_id']}/claim",
                    headers=sofia,
                    json={**claim_payload, "session_id": "sess_sofia"},
                ),
            )
            codes = sorted([r1.status_code, r2.status_code, r3.status_code])
            assert codes == [200, 409, 409]
            for resp in (r1, r2, r3):
                if resp.status_code == 409:
                    body = resp.json()
                    assert body["status"] == "CONFLICT"
                    assert len(body["alternative_open_tasks"]) == 3

            # Identify winner
            winner_headers = (
                maya if r1.status_code == 200 else (devon if r2.status_code == 200 else sofia)
            )
            winner_resp = r1 if r1.status_code == 200 else (r2 if r2.status_code == 200 else r3)
            claimed_version = winner_resp.json()["task"]["version"]
            assert claimed_version == 2

            # 3. Winner appends a note with accidental PII -> scrubbed automatically
            r_note = await client.post(
                f"/api/v1/cases/{case_id}/notes",
                headers=winner_headers,
                json={
                    "note_type": "evidence_finding",
                    "body": "Tenant in Unit 4B called from 415-555-0199 (t@example.com); corroborated open 311.",
                    "evidence_refs": ["SF-100200"],
                    "provenance": "human_verified",
                },
            )
            assert r_note.status_code == 201
            note_body = r_note.json()["note"]["body_redacted"]
            assert "Unit 4B" not in note_body
            assert "415-555-0199" not in note_body
            assert "t@example.com" not in note_body

            # 4. audit_* demographic columns rejected with 400
            r_audit = await client.post(
                f"/api/v1/cases/{case_id}/notes",
                headers=maya,
                json={
                    "note_type": "intake_fact",
                    "body": "Prioritized because audit_black_share is high.",
                },
            )
            assert r_audit.status_code == 400

            # 5. Complete task with Idempotency-Key + safe retry
            idem_headers = {**winner_headers, "Idempotency-Key": "complete-req-001"}
            r_comp1 = await client.post(
                f"/api/v1/cases/{case_id}/tasks/{target_task['task_id']}/complete",
                headers=idem_headers,
                json={
                    "expected_version": claimed_version,
                    "output_summary": {"kept_311s": 2, "decoys_excluded": 1},
                    "evidence_refs": ["SF-100200", "DECOY-SANF-01"],
                },
            )
            assert r_comp1.status_code == 200
            r_comp2 = await client.post(
                f"/api/v1/cases/{case_id}/tasks/{target_task['task_id']}/complete",
                headers=idem_headers,
                json={
                    "expected_version": claimed_version,
                    "output_summary": {"kept_311s": 2, "decoys_excluded": 1},
                    "evidence_refs": ["SF-100200", "DECOY-SANF-01"],
                },
            )
            assert r_comp2.status_code == 200
            assert r_comp2.json()["task"]["version"] == r_comp1.json()["task"]["version"]

            # 6. Save brief draft -> paralegal blocked from approving (403); attorney succeeds (200)
            r_brief = await client.post(
                f"/api/v1/cases/{case_id}/briefs",
                headers=devon,
                json={
                    "brief_payload": {"statute": "CA Civ. Code § 1941.1", "relief": ["BUL-SF-02"]},
                    "submit_for_review": True,
                },
            )
            assert r_brief.status_code == 201
            assert r_brief.json()["brief"]["revision_num"] == 1

            r_forbid = await client.post(
                f"/api/v1/cases/{case_id}/briefs/1/approve", headers=devon
            )
            assert r_forbid.status_code == 403

            r_ok = await client.post(
                f"/api/v1/cases/{case_id}/briefs/1/approve", headers=priya
            )
            assert r_ok.status_code == 200
            assert r_ok.json()["brief"]["status"] == "attorney_approved"

            # 7. Cross-clinic isolation returns 404
            r_cross = await client.get(f"/api/v1/cases/{case_id}/digest", headers=outsider)
            assert r_cross.status_code == 404

            # 8. Attorney fetches coordination digest with delta events & XML
            r_dig = await client.get(
                f"/api/v1/cases/{case_id}/digest",
                headers=priya,
                params={"session_id": "sess_priya"},
            )
            assert r_dig.status_code == 200
            dig = r_dig.json()
            assert len(dig["delta_events"]) >= 4
            assert 'untrusted_user_notes="true"' in dig["digest_xml"]

            # 9. Verify renew, release, takeover, clinic queue, and PATCH status endpoints
            t2 = tasks[1]
            r_c2 = await client.post(
                f"/api/v1/cases/{case_id}/tasks/{t2['task_id']}/claim",
                headers=devon,
                json={"expected_version": 1, "lease_minutes": 10},
            )
            assert r_c2.status_code == 200
            r_ren = await client.post(
                f"/api/v1/cases/{case_id}/tasks/{t2['task_id']}/renew",
                headers=devon,
                json={"expected_version": 2, "lease_minutes": 20},
            )
            assert r_ren.status_code == 200 and r_ren.json()["task"]["version"] == 3

            # Paralegal blocked from force takeover (403); attorney succeeds (200)
            r_take_forbid = await client.post(
                f"/api/v1/cases/{case_id}/tasks/{t2['task_id']}/takeover",
                headers=maya,
                json={"expected_version": 3, "reason": "Trying unauthorized takeover"},
            )
            assert r_take_forbid.status_code == 403
            r_take_ok = await client.post(
                f"/api/v1/cases/{case_id}/tasks/{t2['task_id']}/takeover",
                headers=priya,
                json={"expected_version": 3, "reason": "Urgent pre-hearing handoff"},
            )
            assert r_take_ok.status_code == 200 and r_take_ok.json()["task"]["version"] == 4

            r_rel = await client.post(
                f"/api/v1/cases/{case_id}/tasks/{t2['task_id']}/release",
                headers=priya,
                json={"expected_version": 4, "reason": "Returning to queue"},
            )
            assert r_rel.status_code == 200 and r_rel.json()["task"]["status"] == "open"

            # Clinic-wide open queue & per-case task listing
            r_q = await client.get("/api/v1/tasks", headers=maya)
            assert r_q.status_code == 200 and r_q.json()["count"] == 3
            r_ct = await client.get(f"/api/v1/cases/{case_id}/tasks", headers=maya)
            assert r_ct.status_code == 200 and r_ct.json()["count"] == 4

            # Paralegal blocked from PATCH status (403); stale version returns 400; valid succeeds
            r_st_forbid = await client.patch(
                f"/api/v1/cases/{case_id}/status",
                headers=devon,
                json={"expected_version": 1, "new_status": "closed", "reason": "Nope"},
            )
            assert r_st_forbid.status_code == 403
            r_st_stale = await client.patch(
                f"/api/v1/cases/{case_id}/status",
                headers=priya,
                json={"expected_version": 99, "new_status": "closed", "reason": "Stale"},
            )
            assert r_st_stale.status_code == 400
            r_st_ok = await client.patch(
                f"/api/v1/cases/{case_id}/status",
                headers=priya,
                json={"expected_version": 1, "new_status": "closed", "reason": "Filed"},
            )
            assert r_st_ok.status_code == 200 and r_st_ok.json()["case"]["status"] == "closed"

    asyncio.run(_run())


def test_sessions_and_pluggable_adk_chat_gateway() -> None:
    """Verify Tier 1 session endpoints, 503 when unwired, and live Runner when wired."""

    class _EchoCoordAgent(BaseAgent):
        async def _run_async_impl(self, ctx: Any) -> AsyncGenerator[Event, None]:
            actor = ctx.session.state.get("temp:actor")
            store = ctx.session.state.get("temp:state_store")
            assert actor is not None and store is not None
            yield Event(
                author=self.name,
                content=genai_types.Content(
                    role="model",
                    parts=[
                        genai_types.Part.from_text(
                            text=f"Verified actor={actor.actor_id} clinic={actor.clinic_id}"
                        )
                    ],
                ),
            )

    async def _run() -> None:
        maya = _dev_headers("u_maya", "Maya Lin", "paralegal", "clinic_nyc")

        # 1. Unwired backend returns 503 on /api/v1/chat while /api/v1/sessions works
        unwired_app = create_app(
            state_store=InMemoryCaseStateStore(),
            session_service=InMemorySessionService(),
            allow_dev_headers=True,
        )
        async with _make_client(unwired_app) as client:
            r_sess = await client.post("/api/v1/sessions", headers=maya, json={})
            assert r_sess.status_code == 201
            sid = r_sess.json()["session_id"]

            r_list = await client.get("/api/v1/sessions", headers=maya)
            assert r_list.status_code == 200
            assert any(s["session_id"] == sid for s in r_list.json()["sessions"])

            r_chat_503 = await client.post(
                "/api/v1/chat", headers=maya, json={"message": "Hello", "session_id": sid}
            )
            assert r_chat_503.status_code == 503
            assert "ADK_AGENT_MODULE" in r_chat_503.json()["detail"]

        # 2. Wired backend injects verified temp:actor & temp:state_store into Runner.run_async
        wired_app = create_app(
            state_store=InMemoryCaseStateStore(),
            session_service=InMemorySessionService(),
            root_agent=_EchoCoordAgent(name="echo_coord"),
            allow_dev_headers=True,
        )
        async with _make_client(wired_app) as client:
            r_health = await client.get("/healthz")
            assert r_health.json()["agent_wired"] is True

            r_chat = await client.post(
                "/api/v1/chat", headers=maya, json={"message": "Check intake status"}
            )
            assert r_chat.status_code == 200
            body = r_chat.json()
            assert body["reply"] == "Verified actor=u_maya clinic=clinic_nyc"
            assert body["session_id"]

    asyncio.run(_run())


def test_staff_directory_authoritative_role_resolution() -> None:
    async def _run() -> None:
        directory = InMemoryStaffDirectory(
            {
                "uid-123": {
                    "clinic_id": "clinic_bronx",
                    "role": "supervising_attorney",
                    "display_name": "Priya Nair",
                },
            }
        )
        actor = await _actor_from_claims(
            {"sub": "uid-123", "email": "priya@legalaid.org", "role": "paralegal"},
            auth_source="firebase_jwt",
            staff_directory=directory,
        )
        # Authoritative staff_directory overrides claim role
        assert actor.role.value == "supervising_attorney"
        assert actor.clinic_id == "clinic_bronx"

        # Unknown user without clinic/role claims is rejected
        with pytest.raises(SecurityPolicyError):
            await _actor_from_claims(
                {"sub": "uid-unknown"},
                auth_source="firebase_jwt",
                staff_directory=directory,
            )

    asyncio.run(_run())
