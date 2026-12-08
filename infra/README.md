# Infrastructure & CI/CD (`infra/` and `cloudbuild/`)

This directory contains the Terraform Infrastructure as Code (IaC) framework and helper scripts for deploying the **Affordable Housing Stability & Eviction Prevention Navigator** (`A4I2026-challenge-housing`) to a single Google Cloud project, paired with Google Cloud Build pipelines in `cloudbuild/`.

It is aligned with the team's active branch scaffolding and designed to scale across all four lanes:
- **Data (`main` + `data`)**: NYC metro (`New York` / `new-york`), `a4i_housing` (`US`), `us.a4i-vertex` `CLOUD_RESOURCE` connection, automatic `data_nyc_byod/*.parquet` loading, and all three embedded tables (`complaints_embedded`, `bulletins_embedded`, `statutes_embedded`).
- **Agent (`agent-gary` + `track2_agent`)**: `agent/Dockerfile` serving `adk web` on port `8080`, `GOOGLE_CLOUD_LOCATION=global`, `GOOGLE_GENAI_MODEL=gemini-3.8-flash`, `A4I_*` env vars, Google-managed BigQuery MCP (`https://bigquery.googleapis.com/mcp`), Secret Manager injection, and automated `pytest` CI.
- **Frontend**: Optional Cloud Run service (`enable_frontend_service`) + `cloudbuild/deploy-frontend.yaml` wired directly to the live ADK agent URL.
- **Stateful & Artifact Storage**: GCS bucket (`<project_id>-a4i-artifacts`) for generated briefs/packets and optional Firestore Native DB (`enable_firestore`) for multi-paralegal intake queue tracking or persistent ADK sessions.

## Architecture Provisioned

| Component | Terraform File | Purpose |
|---|---|---|
| **GCP APIs** | `infra/terraform/apis.tf` | Enables BigQuery, BigQuery Connection, Vertex AI, Cloud Run, Artifact Registry, Cloud Build, IAM, Secret Manager, Logging, Monitoring |
| **IAM Service Accounts** | `infra/terraform/iam.tf` | Least-privilege runtime SAs for the ADK agent (`a4i-housing-agent`), optional MCP Toolbox (`a4i-mcp-toolbox`), and Cloud Build deployer (`a4i-cloudbuild-deployer`), plus conditional Secret Manager accessor |
| **BigQuery & Vector Search** | `infra/terraform/bigquery.tf` | Creates dataset `a4i_housing` (`US`), `CLOUD_RESOURCE` connection `us.a4i-vertex`, dataset reader access, and `roles/aiplatform.user` on the connection SA |
| **Cloud Storage** | `infra/terraform/storage.tf` | Private, versioned `<project_id>-a4i-artifacts` bucket for generated legal briefs, intake packets, and BYOD staging artifacts |
| **Firestore (Optional)** | `infra/terraform/firestore.tf` | Toggle `enable_firestore = true` to provision a Firestore Native DB and grant `roles/datastore.user` to the agent SA |
| **Artifact Registry** | `infra/terraform/artifact_registry.tf` | Docker repository `a4i-housing` with retention policy (keeps 10 most recent versions) |
| **Cloud Run** | `infra/terraform/cloud_run.tf` | ADK agent (`a4i-housing-agent`: port `8080`, `min=1..10`, `concurrency=20`, `timeout=300s`, `startup_cpu_boost`, Secret Manager env vars), optional custom frontend (`enable_frontend_service`), and optional MCP Toolbox (`enable_mcp_toolbox`) |
| **Cloud Build Triggers (Optional)** | `infra/terraform/triggers.tf` | Toggle `enable_github_triggers = true` for path-filtered GitHub triggers per lane (`infra/terraform/**`, `agent/**`, `frontend/**`, `data_nyc_byod/**`) |

## Cloud Build Pipelines

| Pipeline | Trigger / Use Case | What It Does |
|---|---|---|
| `cloudbuild/infra-plan.yaml` | PRs (`infra/terraform/**`) | Runs `terraform fmt -check`, `terraform init`, `terraform validate`, and `terraform plan` |
| `cloudbuild/infra-apply.yaml` | Push to `main` (`infra/terraform/**`) | Runs `terraform init`, `terraform plan`, and `terraform apply -auto-approve` |
| `cloudbuild/data-pipeline.yaml` | Push to `main` (`data_nyc*/**`, loader) | Runs `scripts/load.sh new-york`, loads `data_nyc_byod/*.parquet` when present, materializes `complaints_embedded`, `bulletins_embedded`, and `statutes_embedded`, and verifies 0 `DECOY-*` leaks |
| `cloudbuild/agent-ci.yaml` | PRs (`agent/**`) | Runs `pytest` on all `agent/` unit tests and validates `docker build agent/` |
| `cloudbuild/deploy-agent.yaml` | Push to `main` (`agent/**`) | Runs `pytest`, builds `agent/Dockerfile`, pushes to Artifact Registry, and deploys to Cloud Run (`min=1..10`, `concurrency=20`, `timeout=300s`, `--cpu-boost`) |
| `cloudbuild/deploy-frontend.yaml` | Push to `main` (`frontend/**`) | Builds `frontend/Dockerfile`, pushes to Artifact Registry, and deploys to Cloud Run wired to `AGENT_SERVICE_URL` |

## Quickstart (Cloud Shell or Local Terminal)

### 1. Bootstrap Terraform Remote State (once per project)

```bash
export PROJECT_ID="$(gcloud config get-value project)"
bash infra/scripts/bootstrap-state.sh us-central1
```

### 2. Plan & Apply Infrastructure via Cloud Build

```bash
gcloud builds submit --config=cloudbuild/infra-plan.yaml .
gcloud builds submit --config=cloudbuild/infra-apply.yaml .
```

### 3. Load NYC Data & Materialize BigQuery Vector Embeddings

```bash
gcloud builds submit \
  --config=cloudbuild/data-pipeline.yaml \
  --substitutions=_METRO=new-york .
```

### 4. Test, Build & Deploy the ADK Agent (and Optional Frontend)

```bash
gcloud builds submit --config=cloudbuild/agent-ci.yaml .
gcloud builds submit --config=cloudbuild/deploy-agent.yaml .

# Once frontend/Dockerfile is added:
gcloud builds submit --config=cloudbuild/deploy-frontend.yaml .
```
