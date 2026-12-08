# Infrastructure & CI/CD (`infra/` and `cloudbuild/`)

This directory contains the Terraform Infrastructure as Code (IaC) framework and helper scripts for deploying the **Affordable Housing Stability & Eviction Prevention Navigator** (`A4I2026-challenge-housing`) to a single Google Cloud project, paired with Google Cloud Build pipelines in `cloudbuild/`.

It is aligned with the team's active branch scaffolding and designed to scale across all four lanes:
- **Data (`main` + `data`)**: NYC metro (`New York` / `new-york`), `a4i_housing` (`US`), `us.a4i-vertex` `CLOUD_RESOURCE` connection, automatic `data_nyc_byod/*.parquet` loading, and all three embedded tables (`complaints_embedded`, `bulletins_embedded`, `statutes_embedded`).
- **Agent**: `agent/Dockerfile` serves the private Track 1 ADK API on port `8080`. Gemini runs on Vertex AI. ADK queries BigQuery with its runtime identity and can use Google-managed BigQuery MCP.
- **Frontend**: The optional frontend service serves the static workspace and forwards session creation and chat turns to `AGENT_SERVICE_URL`. The server authenticates to the private agent using its Cloud Run identity. Both services require IAM by default.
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
| **Cloud Run** | `infra/terraform/cloud_run.tf` | ADK agent (`a4i-housing-agent`: port `8080`, one instance for in-memory sessions, `concurrency=20`, `timeout=300s`), optional frontend (`enable_frontend_service`), and optional MCP Toolbox (`enable_mcp_toolbox`) |
| **Cloud Build Triggers (Optional)** | `infra/terraform/triggers.tf` | Toggle `enable_github_triggers = true` for path-filtered GitHub triggers per lane (`infra/terraform/**`, `agent/**`, `frontend/**`, `data_nyc_byod/**`) |

## Cloud Build Pipelines

| Pipeline | Trigger / Use Case | What It Does |
|---|---|---|
| `cloudbuild/infra-plan.yaml` | PRs (`infra/terraform/**`) | Runs `terraform fmt -check`, `terraform init`, `terraform validate`, and `terraform plan` |
| `cloudbuild/infra-apply.yaml` | Push to `main` (`infra/terraform/**`) | Runs `terraform init`, `terraform plan`, and `terraform apply -auto-approve` |
| `cloudbuild/data-pipeline.yaml` | Push to `main` (`data_nyc*/**`, loader) | Runs `scripts/load.sh new-york`, loads `data_nyc_byod/*.parquet` when present, materializes `complaints_embedded`, `bulletins_embedded`, and `statutes_embedded`, and verifies 0 `DECOY-*` leaks |
| `cloudbuild/agent-ci.yaml` | PRs (`agent/**`) | Runs `pytest` on all `agent/` unit tests and validates `docker build agent/` |
| `cloudbuild/deploy-agent.yaml` | Push to `main` (`agent/**`) | Builds and deploys `agent/Dockerfile`, then checks that the private ADK API lists `housing_navigator` |
| `cloudbuild/deploy-frontend.yaml` | Push to `main` (`frontend/**`) | Builds and deploys `frontend/Dockerfile`, then loads the UI and creates an ADK session through the private proxy |

## Quickstart (Cloud Shell or Local Terminal)

### 1. Bootstrap Terraform Remote State (once per project)

```bash
export PROJECT_ID="$(gcloud config get-value project)"
bash infra/scripts/bootstrap-state.sh us-central1
```

### 2. Plan & Apply Infrastructure via Cloud Build

```bash
gcloud builds submit --config=cloudbuild/infra-plan.yaml \
  --substitutions=_ENABLE_FRONTEND_SERVICE=true .
gcloud builds submit --config=cloudbuild/infra-apply.yaml \
  --substitutions=_ENABLE_FRONTEND_SERVICE=true .
```

Use the same frontend setting for later applies. For direct Terraform runs, set `enable_frontend_service = true` in the project’s `terraform.tfvars`.

To preserve an existing dataset for another metro, load NYC into a separate dataset. Set `agent_dataset_id` to that dataset in the project's Terraform variables and grant the agent runtime identity BigQuery Data Viewer on it. Set `_DATASET` to the same name for manual data and agent builds.

### 3. Load NYC Data & Materialize BigQuery Vector Embeddings

```bash
gcloud builds submit \
  --config=cloudbuild/data-pipeline.yaml \
  --substitutions=_METRO=new-york .
```

### 4. Test, Build & Deploy the ADK Agent (and Optional Frontend)

```bash
BUILD_SA="projects/${PROJECT_ID}/serviceAccounts/a4i-cloudbuild-deployer@${PROJECT_ID}.iam.gserviceaccount.com"
gcloud builds submit --config=cloudbuild/deploy-agent.yaml --service-account="$BUILD_SA" .
gcloud builds submit --config=cloudbuild/deploy-frontend.yaml --service-account="$BUILD_SA" .
```

Rehearse using a presenter account with `roles/run.invoker` on the frontend. Open Cloud Shell Web Preview on port **8081** after starting the proxy.

```bash
gcloud run services proxy a4i-housing-frontend --region us-central1 --port 8081
```

Choose **Try an example**, submit the fictional NYC intake, and verify that the reply includes BigQuery evidence. Ask a follow-up in the same case. The pipeline’s smoke test verifies routing and session creation. The rehearsal exercises Gemini and BigQuery.

Set `enable_firestore = true` to store ADK case conversations in Firestore. The agent uses the shared Firestore session adapter, and the frontend's protected browser cookie scopes case history. Firestore retains sessions and their events for up to 30 days before TTL cleanup. Shared clinic tasks use the separate collaboration backend.
