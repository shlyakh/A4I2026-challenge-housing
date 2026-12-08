# Housing Navigator frontend

Run from the repository root with Python 3.

~~~bash
python3 -m http.server 4173 --bind 127.0.0.1 --directory frontend
~~~

Open [the local preview](http://127.0.0.1:4173). The first example shows open residential complaints and why three similar records were excluded. **Try an example** also offers a case with no open match. Use fictional intake details.

The preview runs with browser-native modules and CSS. For the integrated app, use React, TypeScript, and Vite to build the UI and serve its static build alongside the ADK API.

### Agent integration

The JSDoc types in `src/agent.js` define a draft contract. `review(intake)` returns `{ sessionId, reply, brief }` and `followUp(sessionId, question)` continues that case. Confirm the contract with the agent lane, then replace the mock adapter with calls to the ADK-backed API. For live responses, include source identifiers and links, qualifying relief rules, and missing evidence in the brief. The UI should receive the case through the backend using the same origin as the frontend.

AG-UI can carry streamed messages, tool activity, and synchronized brief state if the Python ADK backend exposes an AG-UI endpoint. Keep that integration inside the adapter so the intake and brief UI can stay independent of the transport.
