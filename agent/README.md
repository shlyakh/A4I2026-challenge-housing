# Housing Stability & Eviction Prevention Navigator (`agent/`)

Python **Google ADK** multi-agent application for internal legal-aid paralegals and municipal eviction-prevention coordinators (**Track 1: Today at Intake**, with a zero-refactor plug-in slot for **Track 2: This Relief Cycle**).

## Multi-Agent Pipeline (`SequentialAgent` + `AgentTool` + Strict Frontend JSON)

Every turn executes a clean 2-stage `SequentialAgent` pipeline (`root_agent = housing_stability_navigator`) so tool calling and strict Pydantic JSON output never conflict:

```text
housing_stability_navigator (SequentialAgent)
├── Stage 1: intake_coordinator (LlmAgent, output_key="coordinator_draft")
│     ├── AgentTool: habitability_evidence_researcher
│     │     ├── search_habitability_complaints   (AI.EMBED + VECTOR_SEARCH + decoy audit)
│     │     └── bigquery_mcp_toolset             (Google-managed BigQuery MCP, read-only)
│     ├── AgentTool: policy_and_tract_researcher
│     │     ├── match_relief_programs_and_statutes
│     │     ├── get_tract_displacement_context   (4x-safe CTE, 11-char GEOIDs, NO audit_*)
│     │     └── bigquery_mcp_toolset             (Google-managed BigQuery MCP, read-only)
│     ├── AgentTool: equity_audit_and_fallback_agent
│     │     ├── run_post_output_equity_audit     (ONLY tool reading audit_* columns)
│     │     └── draft_311_inspection_packet      (PII-safe zero-311 fallback + photo checklist)
│     └── AgentTool: legal_document_writer_agent (Columbia Law Clear & Active Legal Writing)
└── Stage 2: ui_response_formatter (LlmAgent, tool-free, output_schema=NavigatorResponse, output_key="ui_payload")
```

### Frontend UI JSON Contract (`housing_navigator/schemas.py`)

Every response conforms to **`NavigatorResponse`** (also stored in `session.state["ui_payload"]`) with a top-level `mode` discriminator:

- **`"clarify"`** — Missing key intake context: returns 1–3 crisp `clarifying_questions` with clickable `quick_replies` chips.
- **`"triage_summary"`** — Summary first (`summary_for_paralegal`, 2–4 plain-English sentences the paralegal can read aloud to the tenant) + expandable structured `details` (311 matches, rejected `DECOY-*` drawer, relief funds + `intake_url`s, statutes, `[Modeled]` tract context) + `suggested_next_actions`.
- **`"printable_legal_packet"`** — On-demand printable **`Tenant Action Checklist`** (`[ ]` checkboxes with owner & deadline) + **`Supervising Attorney Brief`**, drafted by `legal_document_writer_agent` following the **Columbia Law School Writing Center — Clear and Active Legal Writing** standard (active voice, plain English, no nominalizations, short scannable blocks).
- **`"equity_audit"`** — Post-output fairness comparison (`selected_tracts` vs. `metro_baseline` vs. `silent_distress_unselected`) physically isolated to `equity_audit_and_fallback_agent`.

## Structure

```text
agent/
├── .env.example                 # Copy to .env (git-ignored) with your GCP project & metro
├── Dockerfile                   # Cloud Run deployment image (serves ADK web + API)
├── pyproject.toml               # Python project metadata & dependencies
├── requirements.txt             # pip / Cloud Run requirements
└── housing_navigator/           # ADK agent package (discovered by `adk web`)
    ├── __init__.py              # Exposes `agent` for ADK discovery
    ├── agent.py                 # Defines `root_agent = SequentialAgent(...)`
    ├── sub_agents.py            # 4 Track 1 specialists + tool-free `ui_response_formatter`
    ├── schemas.py               # Vertex-AI-safe Pydantic `NavigatorResponse` JSON contract
    ├── config.py                # Env-driven GCP, BigQuery, Metro, and MCP config
    ├── prompts.py               # 3-stage interactive + Columbia Law legal writing prompts
    ├── mcp_tools.py             # Google-managed BigQuery MCP server (`McpToolset`)
    └── tools.py                 # 5 custom BigQuery Vector Search, eligibility & fallback tools
```

## Local Setup & Testing (`adk web` in Cloud Shell)

1. **Prerequisites** (from the Data Lane):
   - Five tables loaded into `<PROJECT_ID>.a4i_housing`
   - `us.a4i-vertex` connection granted `roles/aiplatform.user`
   - `a4i_housing.complaints_embedded` materialized (Section 13 of `notebooks/c_housing_01_load_explore.ipynb`)

2. **Configure environment & install dependencies:**

   ```bash
   cd agent
   cp .env.example .env
   # Edit .env: set GOOGLE_CLOUD_PROJECT, GOOGLE_CLOUD_LOCATION=global, GOOGLE_GENAI_MODEL=gemini-3.8-flash, A4I_METRO

   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

3. **Launch ADK Web UI:**

   ```bash
   adk web --port 8080 --allow_origins "regex:https://.*\.cloudshell\.dev"
   ```

   Open **Web Preview → Preview on port 8080** and select **`housing_navigator`**.

## Track 1 Interactive Verification Flow

1. **Turn 1 — Clarify Mode (`mode: "clarify"`):**
   > A tenant just walked in with an eviction notice and needs help.
   *(Expect 2–3 short clarifying questions with `quick_replies` chips—no wall of text.)*

2. **Turn 2 — Summary-First Triage (`mode: "triage_summary"`):**
   > Her hearing is Monday at 9am (in 3 days). Radiators have been ice cold for two weeks and water is leaking near the kitchen breaker box.
   *(Expect short `summary_for_paralegal`, corroborated open residential 311 matches via `VECTOR_SEARCH`, rejected `DECOY-*` near-misses with reasons, eligible relief funds + `intake_url`s, statutes, and `[Modeled]` tract context.)*

3. **Turn 3 — Printable Columbia Law Checklist (`mode: "printable_legal_packet"`):**
   > Generate the printable legal checklist and supervising attorney brief for this case.
   *(Expect active-voice, plain-English `tenant_checklist_items`, `tenant_handout_markdown`, and `attorney_brief_markdown`.)*

4. **Turn 4 — Post-Output Equity Audit (`mode: "equity_audit"`):**
   > Run a post-output Equity Audit on the top 5 compounding hotspot tracts in this metro.

## Deploy to Google Cloud Run

From inside `agent/`:

```bash
PROJECT_ID="$(gcloud config get-value project)"
gcloud run deploy housing-stability-navigator \
  --source . \
  --region us-central1 \
  --allow-unauthenticated \
  --min-instances 1 \
  --set-env-vars "GOOGLE_GENAI_USE_VERTEXAI=TRUE,GOOGLE_CLOUD_PROJECT=${PROJECT_ID},GOOGLE_CLOUD_LOCATION=global,GOOGLE_GENAI_MODEL=gemini-3.8-flash,A4I_DATASET=a4i_housing,A4I_LOCATION=US,A4I_VERTEX_CONNECTION=us.a4i-vertex,A4I_METRO=San Francisco,ENABLE_BIGQUERY_MCP=true"
```
