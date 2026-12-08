# Live demo on Cloud Run

One private Cloud Run service serves the Tailwind UI, ADK sessions, and the agent API. The container opens in live ADK mode. Use fictional tenant details with the real NYC dataset.

## Verify the lab project

Open Cloud Shell in the shared Google Skills project. Confirm the project ID with the data and agent teammates, then run these checks from the repository root on `demo/cloud-run`.

~~~bash
PROJECT_ID="$(gcloud config get-value project)"
REGION=us-central1
printf '%s\n' "$PROJECT_ID"
bq --project_id="$PROJECT_ID" ls a4i_housing
bq --project_id="$PROJECT_ID" show a4i_housing.complaints_embedded
gcloud meta list-files-for-upload
~~~

Confirm the five starter tables and `complaints_embedded` are loaded for New York in the `US` multi-region, and that the `us.a4i-vertex` connection is ready. The files listed for upload should be limited to the Dockerfile and build inputs. Cloud Run, Cloud Build, Artifact Registry, Vertex AI, and BigQuery must be available in the lab project.

Use the lab's approved runtime service account. It needs `roles/bigquery.jobUser` on the project, `roles/bigquery.dataViewer` on the housing dataset, `roles/bigquery.connectionUser` on the connection, `roles/aiplatform.user` for Gemini, and `roles/mcp.toolUser` for BigQuery MCP. The Google-managed connection service account also needs Vertex AI access for embeddings. Give the runtime identity `roles/serviceusage.serviceUsageConsumer` on the project used for MCP quota. The presenter needs `roles/run.invoker`.

## Deploy

Set `DEMO_RUNTIME_SA` to the approved service account email, then deploy from the repository root.

~~~bash
: "${DEMO_RUNTIME_SA:?Set DEMO_RUNTIME_SA to the lab runtime service account email}"
gcloud run deploy housing-intake-demo \
  --source . \
  --project "$PROJECT_ID" \
  --region "$REGION" \
  --service-account "$DEMO_RUNTIME_SA" \
  --no-allow-unauthenticated \
  --max-instances=1 \
  --timeout=180s \
  --set-env-vars "GOOGLE_GENAI_USE_VERTEXAI=TRUE,GOOGLE_CLOUD_PROJECT=$PROJECT_ID,GOOGLE_CLOUD_LOCATION=global,GOOGLE_GENAI_MODEL=gemini-3.8-flash,A4I_DATASET=a4i_housing,A4I_LOCATION=US,A4I_VERTEX_CONNECTION=us.a4i-vertex,A4I_METRO=New York,ENABLE_BIGQUERY_MCP=true"
~~~

Cloud Build compiles the frontend and builds the container. With a single instance, new intakes and follow-ups use the same in-memory session store. A restart clears the demo sessions.

## Open and rehearse

Run the authenticated service proxy in Cloud Shell.

~~~bash
gcloud run services proxy housing-intake-demo \
  --project "$PROJECT_ID" --region "$REGION" --port 8081
~~~

Open Web Preview on port **8081**. Confirm the UI says **Live agent**. Start a fictional intake at **100 Block Avon Place, New York, NY** with a hearing in three days and a report of peeling paint in the bathroom. The NYC data catalog lists an open residential HPD record there as `NYC-19350238`. Rehearse the exact prompt to confirm the search returns a source you can show.

Ask why a record was excluded or what evidence is still needed, then ask for the attorney brief and tenant checklist. Confirm that the demo shows a real source ID and the same session handles the follow-up. Record that live run for the submission.

If a step fails, use Cloud Run logs to distinguish missing IAM permissions, the Gemini model, and BigQuery setup. A successful `/healthz` checks that the web server responds. The rehearsal verifies Gemini and BigQuery.

[Deploying from source](https://docs.cloud.google.com/run/docs/deploying-source-code) · [Accessing private Cloud Run services](https://docs.cloud.google.com/run/docs/authenticating/developers) · [NYC data catalog](../docs/DATA_CATALOG_NYC.md)
