# Housing Navigator frontend

Run from the repository root with Python 3.

~~~bash
python3 -m http.server 4173 --bind 127.0.0.1 --directory frontend
~~~

Open [the local preview](http://127.0.0.1:4173). The first example shows open residential complaints and why three similar records were excluded. **Try an example** also offers a case with no open match. Use fictional intake details.

The preview runs with browser-native modules and CSS. For the integrated app, use React, TypeScript, and Vite to build the UI and serve its static build alongside the ADK API.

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
- `complaints` entries have `id`, `title`, `block`, and `detail`, with an optional `sourceUrl`. `excluded` entries have `id` and `reason`.
- `relief` entries have `title`, `condition`, and `status` (`Possible fit` or `Needs evidence`). They can also include `agency` and `intakeUrl`.
- A brief can include `housingRuleCitation`, `housingRuleUrl`, and `tractContext`. Label any modeled filing counts in `tractContext`.
- Use the ADK session to preserve case context. The API owns session access and retention. Create a fixture implementation of the same contract to test the screen while BigQuery is being set up.

The Python agent can keep using `adk web` for development. Add a small API layer that maps ADK tool results and the agent reply to the response above. Keep source IDs and source links from tool output and return the brief as structured JSON.
