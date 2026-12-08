# Firestore Multi-Agent Session State & Coordination Backend

Production-ready infrastructure and FastAPI backend implementing `"Track open intake tasks across three paralegals without overwriting each other"` for the **A4I 2026 Affordable Housing Stability & Eviction Prevention Navigator**.

Everything—Firestore schema, atomic transactions, TTLs, security rules, cryptographic JWT auth, REST API, Tier 1 ADK `FirestoreSessionService`, Dockerfile, and Cloud Run deploy scripts—is built and tested. **The only step left for Agent Lane is wiring their `root_agent` into the backend.**

---

## 1. Architecture at a Glance

- **Tier 1 (Private Per-User ADK Sessions):** `FirestoreSessionService` (`adk_apps/{app}/users/{uid}/sessions/{sid}`) — persists private chat transcripts and `user:`/`app:` state with 30-day Firestore TTL (`expires_at`), never persisting `temp:*` keys.
- **Tier 2 (Shared Transactional Case State):** `FirestoreCaseStateStore` (`clinics/{clinic_id}/cases/{case_id}/...`) — atomic `@firestore.async_transactional` OCC (`version`), 15-min TTL task leases, append-only `notes`/`events`, versioned `briefs`, per-session `cursors`, and 24-hour TTL `idempotency` keys.
- **Main Backend (`backend/session_state/server.py`):** Cloud Run FastAPI service serving:
  - Full collaborative intake REST API (`/api/v1/cases/**`, `/api/v1/tasks`) for the Frontend Lane
  - Private session endpoints (`/api/v1/sessions`)
  - Pluggable ADK chat gateway (`POST /api/v1/chat`) that injects verified `temp:actor` and `temp:state_store` on every turn
- **Zero-Trust Security:** Cryptographic Cloud IAP / Firebase / OIDC JWT verification (`backend/session_state/auth.py`), server-only `staff_directory/{uid}` role resolution, RBAC matrix, deterministic PII redaction, `audit_*` quarantine, and XML-escaped `<shared_case_state untrusted_user_notes="true">` digest injection.

---

## 2. Two-Command GCP Deployment (Infra / DevOps)

### Step A: Provision Firestore, Indexes, TTLs & Least-Privilege Service Account
```bash
bash scripts/setup_firestore.sh <GCP_PROJECT_ID> nam5 "(default)" housing-state-backend
```
*(Optional — if Frontend uses Firebase Web SDK `onSnapshot` directly:)*
```bash
cd firestore && firebase deploy --only firestore:rules,firestore:indexes --project <GCP_PROJECT_ID>
```

### Step B: Build & Deploy the Backend to Cloud Run
```bash
bash scripts/deploy_backend.sh <GCP_PROJECT_ID> us-central1 housing-state-backend
```
Verify live readiness:
```bash
curl -s <SERVICE_URL>/readyz
```

### Option C: Declarative Terraform IaC (`infra/terraform/`)
To manage **all** Firestore, index, TTL, security rules (`firestore/firestore.rules`), IAM, Artifact Registry, and Cloud Run updates through one consistent IaC surface:
```bash
cd infra/terraform
cp terraform.tfvars.example terraform.tfvars
terraform init
# If you already ran setup_firestore.sh / deploy_backend.sh, adopt existing resources:
bash import_existing.sh <GCP_PROJECT_ID> us-central1 "(default)" housing-state-backend
terraform plan && terraform apply
```
See [`infra/terraform/README.md`](../infra/terraform/README.md) for details.

### Local Development (Zero GCP Credentials Needed)
```bash
SESSION_STATE_BACKEND=memory \
ADK_SESSION_BACKEND=memory \
SESSION_STATE_ALLOW_DEV_HEADERS=true \
PYTHONPATH=backend:agent \
.venv/bin/uvicorn session_state.server:app --reload --port 8080
```
Open interactive Swagger docs at `http://localhost:8080/docs`.

---

## 3. Agent Lane Wire-In (The Only Remaining Step!)

### Step 1: Install `backend/` (or set `PYTHONPATH=backend:agent`) and add 3 lines to `housing_navigator/agent.py` (or `relief_agent/agent.py`)
```bash
pip install -e backend/   # makes `import session_state` available without touching agent/
```
```python
from session_state import (
    COORDINATION_SYSTEM_INSTRUCTION,
    build_case_state_store,
    build_security_callbacks,
    get_coordination_tools,
)

_state_store = build_case_state_store()
_before_agent_cb, _before_tool_cb = build_security_callbacks(_state_store)

root_agent = LlmAgent(
    name="housing_stability_navigator",
    model=_cfg.gemini_model,
    instruction=(
        build_root_instruction(_cfg)
        + "\n\n"
        + COORDINATION_SYSTEM_INSTRUCTION
        + "\n\n{temp:case_digest_xml?}"
    ),
    tools=[*_root_tools, *get_coordination_tools()],
    before_agent_callback=_before_agent_cb,
    before_tool_callback=_before_tool_cb,
)
```

### Step 2: Point the Backend at `root_agent` (1 Env Var)
```bash
gcloud run services update housing-state-backend \
  --project="<GCP_PROJECT_ID>" --region=us-central1 \
  --update-env-vars="ADK_AGENT_MODULE=housing_navigator.agent:root_agent"
```
Now `POST /api/v1/chat` runs `housing_navigator.agent:root_agent` automatically with Tier 1 `FirestoreSessionService`, Tier 2 `FirestoreCaseStateStore`, and verified `temp:actor` injection!

---

## 4. Frontend Lane REST & Real-Time Contract

All authenticated endpoints require a verified Cloud IAP JWT (`X-Goog-IAP-JWT-Assertion`), Firebase Bearer JWT (`Authorization: Bearer <id_token>`), or—in local dev only—`X-Dev-Actor-Id`, `X-Dev-Actor-Name`, `X-Dev-Actor-Role`, `X-Dev-Clinic-Id`.

| Method & Endpoint | Purpose | Key Status Codes |
|---|---|---|
| `GET /healthz`, `GET /readyz` | Cloud Run liveness/readiness probes | `200` |
| `POST /api/v1/cases` | Open new intake case (seeds 4 tasks) or return existing | `200` |
| `GET /api/v1/cases/{case_id}/digest` | Full coordination digest + `delta_events` + XML | `200`, `404` |
| `GET /api/v1/tasks` | Clinic-wide open intake task queue | `200` |
| `POST /api/v1/cases/{case_id}/tasks/{task_id}/claim` | Atomic OCC + TTL claim (`expected_version`) | `200`, **`409 Conflict`** |
| `POST /api/v1/cases/{case_id}/tasks/{task_id}/renew` | Extend active lease | `200`, `409` |
| `POST /api/v1/cases/{case_id}/tasks/{task_id}/release` | Release lease back to open queue | `200`, `409` |
| `POST /api/v1/cases/{case_id}/tasks/{task_id}/takeover` | **Attorney-only** override with audit reason | `200`, `403`, `409` |
| `POST /api/v1/cases/{case_id}/tasks/{task_id}/complete` | Complete claimed task + structured evidence refs | `200`, `409` |
| `POST /api/v1/cases/{case_id}/notes` | Append-only PII-scrubbed attributed case note | `201`, `400` (`audit_*`) |
| `POST /api/v1/cases/{case_id}/briefs` | Save immutable next brief revision | `201` |
| `POST /api/v1/cases/{case_id}/briefs/{rev}/approve` | **Attorney-only** brief approval | `200`, `403` |
| `PATCH /api/v1/cases/{case_id}/status` | **Attorney-only** OCC case status transition | `200`, `403`, `400` |
| `POST /api/v1/sessions`, `GET /api/v1/sessions` | Tier 1 private ADK session lifecycle | `201`, `200` |
| `POST /api/v1/chat` | Send turn to wired ADK `root_agent` | `200`, `503` (unwired) |

**Live Triage Board (`onSnapshot` read-only paths):**
- `clinics/{clinicId}/cases/{caseId}/tasks`
- `clinics/{clinicId}/cases/{caseId}/notes`
- `clinics/{clinicId}/cases/{caseId}/events`
- `clinics/{clinicId}/cases/{caseId}/briefs`

---

## 5. Running the Full Verification Suite

```bash
.venv/bin/pytest tests/test_session_state.py tests/test_backend_api.py -v
```
