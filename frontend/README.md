# Housing Navigator frontend

Run from the repository root with Python 3.

~~~bash
python3 -m http.server 4173 --bind 127.0.0.1 --directory frontend
~~~

Open [the local preview](http://127.0.0.1:4173). The first example shows open residential complaints and why three similar records were excluded. **Try an example** also offers a case with no open match. Use fictional intake details.

After review, use **View intake** to see the original fields. **New intake** opens a blank case, and **Recent cases** reopens the earlier intake with its conversation and brief. The sample workspace keeps recent cases in the current browser tab, including across a reload.

The source preview loads the shared stylesheet directly. The packaged frontend compiles Tailwind CSS v4 utilities with the same stylesheet and theme colors.

### Tailwind build

Run from the repository root with Node.js and npm.

~~~bash
cd frontend
npm ci
npm run build
python3 -m http.server 4174 --bind 127.0.0.1 --directory dist
~~~

Open [the built frontend](http://127.0.0.1:4174). The build writes `frontend/dist` for serving alongside the ADK API. Rebuild after changing frontend files.

### Local ADK preview

Run the `housing_navigator` application from Gary’s agent branch using `adk web --port 8080`. From the frontend directory, run these commands in a separate terminal.

~~~bash
npm run build
python3 scripts/adk_preview.py
~~~

Open [the ADK preview](http://127.0.0.1:4175/?mode=adk) with a fictional intake. The local proxy forwards session creation and runs to the ADK server. The adapter reads the formatter’s `ui_payload` and displays clarifying questions, triage evidence, and any returned checklist or packet. Recent cases are available while the preview remains open. This mode is for local integration testing. The app’s saved-case API remains available through `?mode=live`.

## Cloud Run frontend

`frontend/Dockerfile` compiles the live workspace and starts `server.mjs`. The server serves the UI and forwards intake session creation and chat turns to the ADK service configured by `AGENT_SERVICE_URL`. Cloud Run supplies the frontend identity and Terraform grants it permission to invoke the private agent. See the [deployment steps](../infra/README.md).

To test the same frontend server locally, start the ADK API on port 8000 and run these commands from the frontend directory.

```bash
FRONTEND_AGENT_MODE=adk npm run build
AGENT_SERVICE_URL=http://127.0.0.1:8000 PORT=4175 npm start
```

### Agent integration

The UI uses fixture responses by default. Serve the frontend and the API from the same origin and open `/?mode=live` to send requests to the backend. Live mode starts with an empty intake and surfaces API failures.

| Method and path | JSON request | Success response |
| --- | --- | --- |
| `POST /api/intakes` | `{ "block": "400 block of Demo Street", "hearingDate": "2026-12-14", "description": "The tenant reports no heat." }` | Create a session and return `{ sessionId, reply, brief }`. |
| `POST /api/intakes/{sessionId}/messages` | `{ "question": "What evidence should I collect?" }` | Continue the same session and return `{ sessionId, reply, brief }`. |

Both responses use the same shape. Return the latest full brief for follow-ups. This is a fixture example.

~~~json
{
  "sessionId": "fixture-intake-1",
  "reply": "Ask for written notices and any inspection records.",
  "brief": {
    "metro": "New York, NY",
    "block": "400 block of Demo Street",
    "hearingDate": "2026-12-14",
    "summary": "No open block-level 311 match in this fixture.",
    "complaints": [],
    "excluded": [],
    "relief": [],
    "housingRule": "A housing rule citation is pending review.",
    "nextSteps": ["Ask for written notices and inspection records."],
    "memo": "The tenant reports no heat. Review the timeline and available evidence."
  }
}
~~~

- Use `YYYY-MM-DD` for the hearing date or `""` if it is unknown. Use empty arrays for completed lookups with zero results. Return a non-2xx response for a failed lookup.
- `complaints` entries have `id`, `title`, `block`, and `detail`, with optional `inspectionStatus` and `sourceUrl`. `excluded` entries have `id` and `reason`.
- `relief` entries have `title`, `condition`, and `status` (`Possible fit`, `Needs evidence`, or `Does not fit`). They can also include `id`, `agency`, a `sourceUrl` for program rules, and a separate `intakeUrl` for applying.
- A brief can include `housingRuleCitation`, `housingRuleUrl`, `tractGeoid`, `tractContext`, and `tractSources` entries with `label` and optional `url`. Label Census estimates and modeled filing counts in `tractContext`.
- Use the ADK session to preserve case context. The API owns session access and retention. Create a fixture implementation of the same contract to test the screen while BigQuery is being set up.

The Python agent can keep using `adk web` for development. Add a small API layer that maps ADK tool results and the agent reply to the response above. Keep source IDs and source links from tool output and return the brief as structured JSON.

### Citations and activity

The frontend accepts two optional fields next to `reply` and `brief`. Existing responses using plain `reply` still work.

- `replyParts` is an array of `{ text, citations }` objects. Each citation is `{ kind, id, label }`. Use `complaint`, `excluded`, or `program` with its matching entry ID, `statute` with the brief's `housingRuleCitation`, or `tract` with its `tractGeoid`. A statute or tract citation can omit the ID when its brief section has none. Label citations with the source name or record ID available from the tool.
- `activity` is an array of `{ label, detail }` objects for observed checks and outcomes, for example `{ "label": "Searched city records", "detail": "Found two open residential complaints." }`. Build these summaries from tool results and keep developer diagnostics in ADK.

### Saved cases

In live mode, the frontend keeps reviewed cases in memory for the current page. It can reopen server-saved cases when the backend implements these authenticated endpoints.

| Method and path | JSON response |
| --- | --- |
| `GET /api/intakes` | `{ "cases": [{ "sessionId": "case-1", "block": "400 block of Demo Street", "hearingDate": "", "updatedAt": "2026-12-08T17:30:00.000Z" }] }` |
| `GET /api/intakes/{sessionId}` | `{ intake, turn, messages, updatedAt }` |

Use the original intake and the latest agent turn. Return the conversation in order with `{ role: "user", text }` and `{ role: "assistant", turn }` entries. Each assistant turn retains its brief so citations in prior replies can reopen the relevant record. Use UTC ISO 8601 timestamps for `updatedAt`. Enforce case access on both endpoints and on follow-up requests. The browser stores live case data only in memory.
