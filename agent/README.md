# Housing Stability & Eviction Prevention Navigator (`agent/`)

Python **Google ADK** agent for internal legal-aid paralegals and municipal eviction-prevention coordinators.

## Structure

```text
agent/
├── .env.example                 # Copy to .env (git-ignored) with your GCP project & metro
├── Dockerfile                   # Cloud Run deployment image (serves ADK web + API)
├── pyproject.toml               # Python project metadata & dependencies
├── requirements.txt             # pip / Cloud Run requirements
└── housing_navigator/           # ADK agent package (discovered by `adk web`)
    ├── __init__.py              # Exposes `agent` for ADK discovery
    ├── agent.py                 # Defines `root_agent = LlmAgent(...)`
    ├── config.py                # Env-driven GCP, BigQuery, Metro, and MCP config
    ├── prompts.py               # System instructions, Stabilization Brief schema, guardrails
    ├── mcp_tools.py             # Google-managed BigQuery MCP server (`McpToolset`)
    └── tools.py                 # Custom BigQuery Vector Search & eligibility domain tools
```

## Custom Domain Tools (`housing_navigator/tools.py`)

1. **`search_habitability_complaints`** — Runs brute-force BigQuery `VECTOR_SEARCH` (`AI.EMBED` with `gemini-embedding-2`, `top_k=18`) over `a4i_housing.complaints_embedded`, then applies hard relational filters (`property_type = 'Residential' AND closed_date IS NULL`) and returns **both** eligible matches and excluded near-misses (`DECOY-*` Commercial / Closed cases) with rejection reasons.
2. **`match_relief_programs_and_statutes`** — Enforces `requires_open_habitability_case` and `residential_tenants_only` against `rental_relief_program_bulletins`, routes zero-311 "silent distress" cases to general arrears funds, and returns local `municipal_housing_ordinance_statutes`.
3. **`get_tract_displacement_context`** — Pre-aggregates 4-quarter `court_eviction_filings` in a CTE before joining `acs_tract_housing_tenure` and open 311 counts (avoiding 4× fan-out), preserves 11-character leading-zero GEOIDs, and strictly omits `audit_*` demographic columns.
4. **`run_post_output_equity_audit`** — Strictly post-output Equity Audit comparing selected tracts' `audit_*` shares and `no_vehicle_rate` against the metro baseline and unselected silent-distress tracts.

## Local Setup & Testing (`adk web`)

1. **Prerequisites** (from the Data Lane):
   - Five tables loaded into `<PROJECT_ID>.a4i_housing`
   - `us.a4i-vertex` connection granted `roles/aiplatform.user`
   - `a4i_housing.complaints_embedded` materialized (Section 13 of `notebooks/c_housing_01_load_explore.ipynb`)

2. **Configure environment & install dependencies:**

   ```bash
   cd agent
   cp .env.example .env
   # Edit .env and set GOOGLE_CLOUD_PROJECT and A4I_METRO

   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   # Or with uv: uv venv && uv pip install -r requirements.txt
   ```

3. **Authenticate with Google Cloud (once per machine / Cloud Shell):**

   ```bash
   gcloud auth application-default login
   ```

4. **Launch ADK Web UI:**

   ```bash
   # In Cloud Shell (matches Web Preview on port 8080):
   adk web --port 8080 --allow_origins "regex:https://.*\.cloudshell\.dev"

   # Or locally on your laptop:
   adk web --port 8080
   ```

   Open **Web Preview → Preview on port 8080** (or `http://localhost:8080`), select **`housing_navigator`**, and test with:
   > *"A mother of two has a Monday 9am nonpayment hearing. Radiators have been ice cold for two weeks and ceiling water is dripping near the kitchen breaker box. Check open residential complaints, explain any excluded decoys, match relief funds and statutes, and draft a Tenant Stabilization Brief."*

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

*(Ensure the Cloud Run service account has BigQuery Job User, BigQuery Data Viewer, BigQuery Connection User, and Vertex AI User roles.)*
