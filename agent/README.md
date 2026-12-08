# Housing Stability & Eviction Prevention Navigator (`agent/`)

Python **Google ADK** multi-agent application for internal legal-aid paralegals and municipal eviction-prevention coordinators (**Track 1: Today at Intake**, with a zero-refactor plug-in slot for **Track 2: This Relief Cycle**).

## Multi-Agent Architecture (`AgentTool` Orchestration)

One Root Coordinator (`housing_stability_navigator`) stays in control of the multi-turn conversation and calls three scoped specialist sub-agents via `AgentTool`:

```text
housing_stability_navigator (Root Coordinator — LlmAgent)
├── AgentTool: habitability_evidence_researcher
│     ├── search_habitability_complaints   (AI.EMBED + VECTOR_SEARCH + decoy audit)
│     └── bigquery_mcp_toolset             (Google-managed BigQuery MCP, read-only)
├── AgentTool: policy_and_tract_researcher
│     ├── match_relief_programs_and_statutes
│     ├── get_tract_displacement_context   (4x-safe CTE, 11-char GEOIDs, NO audit_*)
│     └── bigquery_mcp_toolset             (Google-managed BigQuery MCP, read-only)
└── AgentTool: equity_audit_and_fallback_agent
      ├── run_post_output_equity_audit     (ONLY tool reading audit_* columns)
      └── draft_311_inspection_packet      (PII-safe zero-311 fallback + photo checklist)
```

> **Physical `audit_*` Isolation:** Neither Track 1 research sub-agent has access to `run_post_output_equity_audit`, guaranteeing by architecture that demographic shares never leak into intake triage or eligibility recommendations.

## Structure

```text
agent/
├── .env.example                 # Copy to .env (git-ignored) with your GCP project & metro
├── Dockerfile                   # Cloud Run deployment image (serves ADK web + API)
├── pyproject.toml               # Python project metadata & dependencies
├── requirements.txt             # pip / Cloud Run requirements
└── housing_navigator/           # ADK agent package (discovered by `adk web`)
    ├── __init__.py              # Exposes `agent` for ADK discovery
    ├── agent.py                 # Defines `root_agent` + `AgentTool` orchestration
    ├── sub_agents.py            # Scoped Track 1 research & governance specialist agents
    ├── config.py                # Env-driven GCP, BigQuery, Metro, and MCP config
    ├── prompts.py               # Root + per-specialist system instructions & guardrails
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
   # In Cloud Shell (matches Web Preview on port 8080):
   adk web --port 8080 --allow_origins "regex:https://.*\.cloudshell\.dev"

   # Or locally on your laptop:
   adk web --port 8080
   ```

   Open **Web Preview → Preview on port 8080** and select **`housing_navigator`**.

## Track 1 Verification Prompts

1. **Urgent Monday Intake + Decoy Trap Check** *(verifies `VECTOR_SEARCH`, `DECOY-*` rejection, statutes, relief funds, `[Modeled]` provenance, and 7-section Stabilization Brief)*:
   > A mother of two has a Monday 9am nonpayment hearing (3 days away). Radiators have been ice cold for two weeks and water from upstairs is dripping near the kitchen breaker box. Corroborate open residential 311 complaints, explain any excluded decoys, match applicable statutes and emergency relief funds, include tract context, and draft a Tenant Stabilization Brief.

2. **Zero-311 "Silent Distress" Fallback Check** *(verifies routing to `requires_open_habitability_case = FALSE` funds + `draft_311_inspection_packet`)*:
   > Suppose there are NO open residential 311 complaints on this tenant's block (hearing in 2 days, severe sewage backup and mold). Which relief funds can we apply for today, and draft a PII-safe 311 inspection request plus pre-hearing evidence checklist for the paralegal.

3. **Post-Output Equity Audit Check** *(verifies isolated `equity_audit_and_fallback_agent`)*:
   > Show me the top 5 compounding hotspot tracts in the metro, then run a post-output Equity Audit comparing those 5 tracts against the metro baseline and unselected silent-distress tracts.

4. **BigQuery Managed MCP Verification**:
   > Using BigQuery MCP, list the tables in `a4i_housing` and confirm `complaints_embedded` is present.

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

*(Keep `--region us-central1` for Cloud Run itself while setting `GOOGLE_CLOUD_LOCATION=global` inside `--set-env-vars` so `gemini-3.8-flash` / `gemini-4-hydrogen` resolve cleanly. Ensure the Cloud Run service account has BigQuery Job User, BigQuery Data Viewer, BigQuery Connection User, and Vertex AI User roles.)*
