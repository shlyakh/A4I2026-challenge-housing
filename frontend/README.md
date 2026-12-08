# Housing Navigator frontend

The Node server serves the intake workspace and proxies case creation, case history, and conversation turns to the Housing Navigator ADK API. The frontend server authenticates to the private ADK service with its Cloud Run service account.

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

Open [Housing Navigator](http://127.0.0.1:4175/). Enter a street block, the tenant's account, and a hearing date if available. **Review case** starts the case. The conversation accepts follow-ups, and **Recent cases** reopens previous intakes using the browser's protected session cookie.

## Cloud Run

Follow the [deployment guide](../infra/README.md). With Firestore enabled, ADK saves session events and state, including the intake and structured brief. The workspace can reopen cases after a refresh or a service restart. The browser cookie scopes access to that browser. Shared clinic task assignments use the separate [collaboration backend](../docs/SESSION_STATE_FIRESTORE.md).

The server exposes `POST /api/cases`, `GET /api/cases`, `GET /api/cases/{id}`, and `POST /run` on the same origin as the UI. It forwards only the allowed requests and sends the browser the formatted brief and tool summaries.
