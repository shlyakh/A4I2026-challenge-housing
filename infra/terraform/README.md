# Terraform IaC — Firestore Multi-Agent Session State & Cloud Run Backend

Declarative single-surface infrastructure management for:
- GCP APIs (`firestore`, `firebaserules`, `run`, `cloudbuild`, `artifactregistry`, `iam`)
- **Firestore Native database** (`(default)`), composite indexes (`tasks` collection group + case order), and native TTL policies (`idempotency.expires_at`, `sessions.expires_at`)
- **Firestore security rules** deployed directly from [`firestore/firestore.rules`](../../firestore/firestore.rules) via `google_firebaserules_ruleset` + `google_firebaserules_release`
- **Least-privilege service account** (`roles/datastore.user`, `roles/aiplatform.user`, read-only BigQuery)
- **Artifact Registry** Docker repository and **Cloud Run v2** backend service

## Quick Start

```bash
cd infra/terraform
cp terraform.tfvars.example terraform.tfvars
# Edit terraform.tfvars with your project_id and container_image

terraform init
terraform plan
terraform apply
```

## Adopting Already-Provisioned `gcloud` Resources (Zero Recreate)

If your team bootstrapped the project using `scripts/setup_firestore.sh` and `scripts/deploy_backend.sh`, import those live resources into Terraform state first so all future updates flow cleanly through `terraform apply`:

```bash
cd infra/terraform
terraform init
bash import_existing.sh <GCP_PROJECT_ID> us-central1 "(default)" housing-state-backend
terraform plan
```

## Updating Any Configuration via Terraform

- **Wire in an ADK agent:** set `adk_agent_module = "housing_navigator.agent:root_agent"` in `terraform.tfvars` → `terraform apply`
- **Update Firestore security rules:** edit `firestore/firestore.rules` → `terraform apply` (automatically publishes a new ruleset & updates the release)
- **Roll out a new container digest:** update `container_image` → `terraform apply`
