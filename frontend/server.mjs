import { createHash, randomBytes } from "node:crypto";
import { readFile } from "node:fs/promises";
import { createServer } from "node:http";
import { pathToFileURL } from "node:url";

const appName = "housing_navigator";
const sessionIdPattern = /^[a-zA-Z0-9-]{1,128}$/;
const casePath = /^\/api\/cases\/([a-zA-Z0-9-]{1,128})$/;
const cookieName = "housing_browser";
const metadataIdentity = "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/identity";
const maxRequestSize = 16 * 1024;

function browserKey(request) {
  const cookies = request.headers.cookie?.split(";") ?? [];
  const value = cookies.map((cookie) => cookie.trim()).find((cookie) => cookie.startsWith(cookieName + "="));
  const key = value?.slice(cookieName.length + 1);
  return /^[a-f0-9]{64}$/.test(key ?? "") ? key : null;
}

function sendJson(response, status, body) {
  response.writeHead(status, { "Content-Type": "application/json", "Cache-Control": "no-store" });
  response.end(JSON.stringify(body));
}

async function readJson(request) {
  const chunks = [];
  let size = 0;
  for await (const chunk of request) {
    size += chunk.length;
    if (size <= maxRequestSize) chunks.push(chunk);
  }
  if (size > maxRequestSize) throw new RangeError("Request is too large.");
  return JSON.parse(Buffer.concat(chunks).toString("utf8"));
}

function validIntake(intake) {
  return typeof intake?.block === "string" && intake.block.trim().length > 0 && intake.block.length <= 120 &&
    typeof intake.description === "string" && intake.description.trim().length > 0 && intake.description.length <= 1200 &&
    (intake.propertyType === undefined || ["Residential", "Commercial"].includes(intake.propertyType)) &&
    typeof intake.hearingDate === "string" && /^(?:\d{4}-\d{2}-\d{2})?$/.test(intake.hearingDate);
}

function projectEvents(events) {
  if (!Array.isArray(events)) throw new Error("Expected ADK events.");
  return events.map((event) => {
    const uiPayload = event.actions?.stateDelta?.ui_payload;
    const parts = [];
    for (const part of event.content?.parts ?? []) {
      if (part.functionResponse) {
        const { name, response } = part.functionResponse;
        parts.push({ functionResponse: { name, response: { error: Boolean(response?.error || response?.result?.error) } } });
      }
      if ((event.author === "ui_response_formatter" || event.author === "user") &&
          !part.thought && typeof part.text === "string") {
        parts.push({ text: part.text });
      }
    }
    return {
      invocationId: event.invocationId,
      author: event.author,
      partial: event.partial,
      errorCode: event.errorCode,
      actions: uiPayload == null ? undefined : { stateDelta: { ui_payload: uiPayload } },
      content: { parts },
    };
  });
}

export function createFrontendServer({ agentUrl, googleMapsApiKey, neighborhoodMapUrl, upstreamFetch = fetch }) {
  const agent = new URL(agentUrl);
  const local = agent.protocol === "http:" && ["127.0.0.1", "localhost"].includes(agent.hostname);
  if ((!local && agent.protocol !== "https:") || agent.username || agent.password ||
      agent.pathname !== "/" || agent.search || agent.hash) {
    throw new Error("AGENT_SERVICE_URL must be a Cloud Run HTTPS origin or a local loopback origin.");
  }
  const identityUrl = new URL(metadataIdentity);
  identityUrl.searchParams.set("audience", agent.origin);

  async function callAgent(path, method, body) {
    const signal = AbortSignal.timeout(230_000);
    const headers = { Accept: "application/json", "Content-Type": "application/json" };
    if (!local) {
      const token = await upstreamFetch(identityUrl, {
        headers: { "Metadata-Flavor": "Google" },
        signal: AbortSignal.any([signal, AbortSignal.timeout(5_000)]),
        redirect: "error",
      });
      if (!token.ok) throw new Error("Cloud Run identity token unavailable.");
      headers.Authorization = "Bearer " + (await token.text()).trim();
    }
    return upstreamFetch(new URL(path, agent), {
      method, headers, body: JSON.stringify(body), signal, redirect: "error",
    });
  }

  return createServer({ requestTimeout: 15_000 }, async (request, response) => {
    const path = request.url.split("?")[0];
    const method = request.method;
    const opening = method === "POST" && path === "/api/cases";
    const listing = method === "GET" && path === "/api/cases";
    const savedCase = method === "GET" && casePath.exec(path);
    const sending = method === "POST" && path === "/run";

    if (!opening && !listing && !savedCase && !sending) {
      if (method === "GET" && path === "/api/map-config") {
        // This key is intended for browsers and must have website and API restrictions.
        return sendJson(response, 200, { apiKey: googleMapsApiKey || null, neighborhoodMapUrl: neighborhoodMapUrl || null });
      }
      if (method === "GET" && path === "/healthz") return sendJson(response, 200, { status: "ok" });
      const contentType = path === "/" ? "text/html" : path === "/assets/app.css" ? "text/css" :
        /^\/src\/[a-z-]+\.js$/.test(path) ? "text/javascript" : null;
      if (!contentType || (method !== "GET" && method !== "HEAD")) {
        return sendJson(response, 404, { error: "Not found." });
      }
      try {
        const data = await readFile(new URL("./dist" + (path === "/" ? "/index.html" : path), import.meta.url));
        response.writeHead(200, { "Content-Type": contentType + "; charset=utf-8", "Cache-Control": "no-cache" });
        return response.end(method === "HEAD" ? undefined : data);
      } catch {
        return sendJson(response, 404, { error: "Not found." });
      }
    }

    const existingKey = browserKey(request);
    if (!existingKey && listing) return sendJson(response, 200, { cases: [] });
    if (!existingKey && !opening) return sendJson(response, 404, { error: "Case not found." });
    const key = existingKey ?? randomBytes(32).toString("hex");
    const userId = "browser-" + createHash("sha256").update(key).digest("hex");
    const sessions = "/apps/" + appName + "/users/" + userId + "/sessions";
    const agentPath = sending ? "/run" : savedCase ? sessions + "/" + savedCase[1] : sessions;
    let agentRequest;
    if (method === "POST") {
      if (request.headers["content-type"]?.split(";")[0].trim().toLowerCase() !== "application/json") {
        return sendJson(response, 415, { error: "Send a JSON request." });
      }
      let body;
      try {
        body = await readJson(request);
      } catch (error) {
        return sendJson(response, error instanceof RangeError ? 413 : 400, { error: "Invalid intake request." });
      }
      if (opening) {
        if (!validIntake(body)) return sendJson(response, 400, { error: "Enter a street block and describe what happened." });
        const { block, hearingDate, description, propertyType } = body;
        agentRequest = { state: { intake: { block: block.trim(), hearingDate, description: description.trim(), propertyType } } };
      } else {
        const { sessionId, text } = body ?? {};
        if (typeof sessionId !== "string" || !sessionIdPattern.test(sessionId) ||
            typeof text !== "string" || !text.trim() || text.length > 4_000) {
          return sendJson(response, 400, { error: "A case and a message are required." });
        }
        agentRequest = { appName, userId, sessionId, newMessage: { role: "user", parts: [{ text }] } };
      }
    }
    try {
      const upstream = await callAgent(agentPath, method, agentRequest);
      if (!upstream.ok) {
        console.error("ADK returned HTTP", upstream.status);
        await upstream.body?.cancel();
        const status = [400, 404, 422].includes(upstream.status) ? upstream.status : 502;
        return sendJson(response, status, { error: status === 404 ? "Case not found." : "The ADK service could not complete the request." });
      }
      const data = await upstream.json();
      if (opening) {
        if (typeof data.id !== "string" || !sessionIdPattern.test(data.id)) throw new Error("Missing ADK session ID.");
        if (!existingKey) {
          response.setHeader("Set-Cookie", cookieName + "=" + key + "; Path=/; HttpOnly; SameSite=Strict; Max-Age=2592000" + (local ? "" : "; Secure"));
        }
        return sendJson(response, upstream.status, { id: data.id });
      }
      if (listing) {
        const cases = data.filter((session) => validIntake(session.state?.intake) && session.state?.ui_payload)
          .sort((first, second) => second.lastUpdateTime - first.lastUpdateTime)
          .slice(0, 25)
          .map((session) => ({
            sessionId: session.id,
            block: session.state.intake.block,
            hearingDate: session.state.intake.hearingDate,
            updatedAt: new Date((Number(session.lastUpdateTime) || 0) * 1000).toISOString(),
          }));
        return sendJson(response, 200, { cases });
      }
      if (savedCase) {
        if (!validIntake(data.state?.intake)) return sendJson(response, 404, { error: "Case not found." });
        return sendJson(response, 200, { intake: data.state.intake, events: projectEvents(data.events ?? []) });
      }
      return sendJson(response, upstream.status, projectEvents(data));
    } catch (error) {
      const timeout = error.name === "TimeoutError";
      console.error(timeout ? "ADK request timed out" : "ADK request failed");
      return sendJson(response, timeout ? 504 : 502, {
        error: timeout
          ? "The agent took too long to respond. Check Clinic sessions before trying again."
          : "The ADK service is unavailable.",
      });
    }
  });
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? "").href) {
  createFrontendServer({
    agentUrl: process.env.AGENT_SERVICE_URL,
    googleMapsApiKey: process.env.GOOGLE_MAPS_API_KEY,
    neighborhoodMapUrl: process.env.A4I_MAP_BASE_URL,
  }).listen(Number(process.env.PORT ?? 8080), "0.0.0.0");
}
