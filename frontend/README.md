# Housing Navigator frontend

The Node server serves the two-stage NYC intake workspace and proxies case creation, history, and conversation to the Housing Navigator ADK API. Its Cloud Run service account authenticates requests to the private ADK service.

## Local development

Run the ADK API from the repository's agent directory.

```bash
adk api_server --host 127.0.0.1 --port 8000 --no_use_local_storage .
```

Start the frontend from the frontend directory.

```bash
npm ci
npm run build
AGENT_SERVICE_URL=http://127.0.0.1:8000 PORT=4175 npm start
```

Open [Housing Navigator](http://127.0.0.1:4175/). Enter the NYC street block, property type, tenant's account, and optional court date. **Review case & open 3D triage** starts the conversation and evidence review. **Clinic sessions** reopens saved intakes using the browser's protected session cookie.

The open and excluded records in the map come from the active ADK case. The isometric view works offline and shows generalized block locations and real tract boundaries where the starter data contains them. Buildings in that view are illustrative. Set `GOOGLE_MAPS_API_KEY` on the frontend runtime to enable optional photorealistic imagery. Use a separate Maps JavaScript API browser key restricted to the frontend website origins and the required Maps API. The browser loads this key from `/api/map-config`.

Set `A4I_MAP_BASE_URL` on the frontend runtime to the HTTPS neighborhood map URL. The link opens the map at the approximate block or tract if available, using coordinates from the bundled evidence index. Without a location it opens the city overview. The Cloud Build frontend deployment looks up the `a4i-nyc-neighborhood-map` service in the deployment region.

## Cloud Run

Follow the [deployment guide](../infra/README.md). With Firestore enabled, ADK saves the intake, conversation events, and structured brief. The browser cookie scopes access to saved cases. Shared clinic task assignments use the separate [collaboration backend](../docs/SESSION_STATE_FIRESTORE.md).

The same-origin ADK routes are `POST /api/cases`, `GET /api/cases`, `GET /api/cases/{id}`, and `POST /run`. The proxy forwards the formatted brief and high-level tool summaries.
