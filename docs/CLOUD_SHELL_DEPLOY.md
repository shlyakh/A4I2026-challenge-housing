# Google Cloud Shell Setup & Deployment Guide

End-to-end runbook for setting up `A4I2026-challenge-housing` (NYC metro), configuring BigQuery + Vertex AI embeddings (`AI.EMBED` + `VECTOR_SEARCH`), and deploying your ADK agent or frontend to **Cloud Run** from **Google Cloud Shell**.

---

## 1. Open Cloud Shell & Clone the Repository

Click the **Activate Cloud Shell (`>_`)** icon in the top-right corner of the Google Cloud Console, then clone inside `$HOME` (files inside `$HOME` persist across Cloud Shell restarts):

```bash
cd ~
git clone https://github.com/shlyakh/A4I2026-challenge-housing.git
cd A4I2026-challenge-housing
git checkout main   # or: git checkout feat/nyc-neighborhood-proximity
```

---

## 2. Verify GCP Project & Enable Required APIs

```bash
PROJECT_ID="$(gcloud config get-value project)"
echo "Active project: ${PROJECT_ID}"

gcloud services enable \
  bigquery.googleapis.com \
  aiplatform.googleapis.com \
  run.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com
```

If `PROJECT_ID` is empty, set it first:
```bash
gcloud config set project YOUR_PROJECT_ID
```

---

## 3. Create the BigQuery ↔ Vertex AI Connection (Once per Project)

Required for `AI.EMBED` and `VECTOR_SEARCH` in [`notebooks/c_housing_02_byod_bq_embed.ipynb`](../notebooks/c_housing_02_byod_bq_embed.ipynb) (`connection_id => 'us.a4i-vertex'`):

```bash
bq mk --connection --location=US --project_id="${PROJECT_ID}" \
  --connection_type=CLOUD_RESOURCE a4i-vertex

SA="$(bq show --format=json --connection "${PROJECT_ID}.us.a4i-vertex" \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["cloudResource"]["serviceAccountId"])')"

gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
  --member="serviceAccount:${SA}" \
  --role="roles/aiplatform.user"
```

> Wait ~60 seconds after the IAM binding for Vertex AI permissions to propagate.

---

## 4. Load Starter & BYOD Tables + Embeddings

### Starter NYC Tables (Skip if Already Run in Colab)
```bash
bash scripts/load.sh new-york
```

### BYOD Tables, NYC 2020 NTA Neighborhoods & Vector Embeddings
Import and run [`notebooks/c_housing_02_byod_bq_embed.ipynb`](../notebooks/c_housing_02_byod_bq_embed.ipynb) in **Colab Enterprise** (**Runtime → Run all**). It loads the five pre-built Parquet files in `data_nyc_byod/` (`byod_hpd_open_bldg`, `byod_pluto_residential_lots`, `byod_hpd_conh`, `byod_rules`, `byod_nyc_nta_2020`), creates the spatial tract/NTA/proximity views (`byod_tract_nta_crosswalk`, `byod_v_neighborhood_summary`, `byod_v_311_hpd_corroboration`, `byod_v_heat_season_lows`), and materializes `complaints_embedded`, `bulletins_embedded`, and `statutes_embedded`.

---

## 5. Preview & Deploy the ADK Agent (`agent/`) to Cloud Run

### Local Preview in Cloud Shell
```bash
adk web --allow_origins "regex:https://.*\.cloudshell\.dev" agent/
```
*(Passing `--allow_origins` prevents `403 Forbidden` errors on `/dev-ui/*.js` when proxied through Cloud Shell Web Preview.)*

Click **Web Preview → Preview on port 8000** in Cloud Shell to test interactively.

### Deploy to Cloud Run
```bash
adk deploy cloud_run \
  --project="${PROJECT_ID}" \
  --region=us-central1 \
  --service_name=a4i-housing-navigator \
  --with_ui \
  agent/
```

---

## 6. Deploy a Custom Frontend or MCP Toolbox to Cloud Run

From any directory containing a `Dockerfile` (or Cloud Buildpack-compatible app):

```bash
gcloud run deploy a4i-housing-ui \
  --source . \
  --region=us-central1 \
  --min-instances=1 \
  --allow-unauthenticated
```

> **Tip:** Set `--min-instances=1` for MCP Toolbox and demo services so Cloud Run stays warm with zero cold starts during your 3-minute recorded walkthrough.

---

## 7. Quick Verification Commands

```bash
# List tables & views in a4i_housing
bq ls --project_id="${PROJECT_ID}" a4i_housing

# List deployed Cloud Run services and live URLs
gcloud run services list --region=us-central1
```
