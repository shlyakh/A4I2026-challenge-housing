# Infrastructure & CI/CD (`infra/` and `cloudbuild/`)

This directory contains the Terraform Infrastructure as Code (IaC) framework and helper scripts for deploying the **Affordable Housing Stability & Eviction Prevention Navigator** (`A4I2026-challenge-housing`) to a single Google Cloud project, paired with Google Cloud Build pipelines in `cloudbuild/`.

It is aligned with the team's active branch scaffolding:
- **Data (`main` + `data`)**: NYC metro (`New York` / `new-york`), `a4i_housing` (`US`), `us.a4i-vertex` `CLOUD_RESOURCE` connection, optional `data_nyc_byod/*.parquet` tables, and all three embedded tables (`complaints_embedded`, `bulletins_embedded`, `statutes_embedded`).
- **Agent (`agent-gary` + `track2_agent`)**: `agent/Dockerfile` serving `adk web` on port `8080`, `GOOGLE_CLOUD_LOCATION=global`, `GOOGLE_GENAI_MODEL=gemini-3.8-flash`, `A4I_*` env vars, and Google's managed BigQuery MCP server (`https://bigquery.googleapis.com/mcp`).

## Architecture Provisioned

| Component | Terraform File | Purpose |
|---|---|---|
| **GCP APIs** | `infra/terraform/apis.tf` | Enables BigQuery, BigQuery Connection, Vertex AI, Cloud Run, Artifact Registry, Cloud Build, IAM, Secret Manager, Logging, Monitoring |
| **IAM Service Accounts** | `infra/terraform/iam.tf` | Least-privilege runtime SAs for the ADK agent (`a4i-housing-agent`), optional MCP Toolbox (`a4i-mcp-toolbox`), and Cloud Build deployer (`a4i-cloudbuild-deployer`) |
| **BigQuery & Vector Search** | `infra/terraform/bigquery.tf` | Creates dataset `a4i_housing` (`US`), `CLOUD_RESOURCE` connection `us.a4i-vertex`, dataset reader access, and `roles/aiplatform.user` on the connection SA |
| **Artifact Registry** | `infra/terraform/artifact_registry.tf` | Docker repository `a4i-housing` with retention policy (keeps 10 most recent versions) |
| **Cloud Run** | `infra/terraform/cloud_run.tf` | ADK agent service (`a4i-housing-agent`, port `8080`, `--min-instances=1`, matching `housing_navigator/config.py` env vars) and optional MCP Toolbox service (`enable_mcp_toolbox = false` by default) |

## Cloud Build Pipelines

| Pipeline | Trigger / Use Case | What It Does |
|---|---|---|
| `cloudbuild/infra-plan.yaml` | Pull requests / manual check | Runs `terraform fmt -check`, `terraform init`, `terraform validate`, and `terraform plan` |
| `cloudbuild/infra-apply.yaml` | Merge to `main` / manual deploy | Runs `terraform init`, `terraform plan`, and `terraform apply -auto-approve` |
| `cloudbuild/data-pipeline.yaml` | Manual or data changes | Runs `scripts/load.sh new-york`, loads `data_nyc_byod/*.parquet` when present, materializes `complaints_embedded`, `bulletins_embedded`, and `statutes_embedded` via `AI.EMBED`, and verifies 0 `DECOY-*` leaks |
| `cloudbuild/deploy-agent.yaml` | Merge to `main` (`agent/**`) / manual | Builds `agent/Dockerfile`, pushes to Artifact Registry, and deploys to Cloud Run (`--min-instances=1`, port `8080`, `GOOGLE_CLOUD_LOCATION=global`) |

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

### 4. Build & Deploy the ADK Agent (after merging `agent-gary` / `agent/Dockerfile`)

```bash
gcloud builds submit --config=cloudbuild/deploy-agent.yaml .
```

## Optional: Running Terraform Locally

```bash
cd infra/terraform
cp terraform.tfvars.example terraform.tfvars
# Edit terraform.tfvars with your project_id
terraform init -backend-config="bucket=${PROJECT_ID}-tfstate"
terraform plan
terraform apply
```
