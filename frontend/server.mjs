import { readFile } from "node:fs/promises";
import { createServer } from "node:http";
import { pathToFileURL } from "node:url";

const appName = "housing_navigator";
const userIdPattern = /^preview-[a-f0-9]{32}$/;
const sessionPath = /^\/apps\/housing_navigator\/users\/(preview-[a-f0-9]{32})\/sessions$/;
const metadataIdentity = "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/identity";
const maxRequestSize = 16 * 1024;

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
      if (event.author === "ui_response_formatter" && !part.thought && typeof part.text === "string") {
        parts.push({ text: part.text });
      }
    }
    return {
      author: event.author,
      partial: event.partial,
      errorCode: event.errorCode,
      actions: uiPayload == null ? undefined : { stateDelta: { ui_payload: uiPayload } },
      content: { parts },
    };
  });
}

export function createFrontendServer({ agentUrl, upstreamFetch = fetch }) {
  const agent = new URL(agentUrl);
  const local = agent.protocol === "http:" && ["127.0.0.1", "localhost"].includes(agent.hostname);
  if ((!local && agent.protocol !== "https:") || agent.username || agent.password ||
      agent.pathname !== "/" || agent.search || agent.hash) {
    throw new Error("AGENT_SERVICE_URL must be a Cloud Run HTTPS origin or a local loopback origin.");
  }
  const identityUrl = new URL(metadataIdentity);
  identityUrl.searchParams.set("audience", agent.origin);

  async function callAgent(path, body) {
    const signal = AbortSignal.timeout(110_000);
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
      method: "POST", headers, body: JSON.stringify(body), signal, redirect: "error",
    });
  }

  return createServer({ requestTimeout: 15_000 }, async (request, response) => {
    const path = request.url;
    if (request.method === "GET" && path === "/healthz") return sendJson(response, 200, { status: "ok" });
    if (request.method === "GET" || request.method === "HEAD") {
      const asset = path.split("?")[0];
      const contentType = asset === "/" ? "text/html" : asset === "/assets/app.css" ? "text/css" :
        /^\/src\/[a-z-]+\.js$/.test(asset) ? "text/javascript" : null;
      if (!contentType) return sendJson(response, 404, { error: "Not found." });
      try {
        const data = await readFile(new URL("./dist" + (asset === "/" ? "/index.html" : asset), import.meta.url));
        response.writeHead(200, { "Content-Type": contentType + "; charset=utf-8", "Cache-Control": "no-cache" });
        return response.end(request.method === "HEAD" ? undefined : data);
      } catch {
        return sendJson(response, 404, { error: "Not found." });
      }
    }

    const openingSession = sessionPath.test(path);
    if (request.method !== "POST" || (!openingSession && path !== "/run")) {
      return sendJson(response, 404, { error: "Not found." });
    }
    if (request.headers["content-type"]?.split(";")[0].trim().toLowerCase() !== "application/json") {
      return sendJson(response, 415, { error: "Send a JSON request." });
    }

    let body;
    try {
      body = await readJson(request);
    } catch (error) {
      return sendJson(response, error instanceof RangeError ? 413 : 400, { error: "Invalid intake request." });
    }
    let agentRequest = {};
    if (!openingSession) {
      const { userId, sessionId, newMessage } = body ?? {};
      const prompt = newMessage?.parts?.[0]?.text;
      if (typeof userId !== "string" || !userIdPattern.test(userId) || typeof sessionId !== "string" || !sessionId ||
          typeof prompt !== "string" || !prompt.trim() || prompt.length > 4_000) {
        return sendJson(response, 400, { error: "A session and a case message are required." });
      }
      agentRequest = { appName, userId, sessionId, newMessage: { role: "user", parts: [{ text: prompt }] } };
    }
    try {
      const upstream = await callAgent(path, agentRequest);
      if (!upstream.ok) {
        console.error("ADK returned HTTP", upstream.status);
        await upstream.body?.cancel();
        const status = [400, 404, 422].includes(upstream.status) ? upstream.status : 502;
        return sendJson(response, status, { error: "The ADK service could not complete the request." });
      }
      const data = await upstream.json();
      if (openingSession && (typeof data.id !== "string" || !data.id)) throw new Error("Missing ADK session ID.");
      return sendJson(response, upstream.status, openingSession ? { id: data.id } : projectEvents(data));
    } catch (error) {
      const timeout = error.name === "TimeoutError";
      console.error(timeout ? "ADK request timed out" : "ADK request failed");
      return sendJson(response, timeout ? 504 : 502, { error: "The ADK service is unavailable." });
    }
  });
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? "").href) {
  createFrontendServer({ agentUrl: process.env.AGENT_SERVICE_URL }).listen(Number(process.env.PORT ?? 8080), "0.0.0.0");
}
