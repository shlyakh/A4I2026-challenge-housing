/** @typedef {import("./agent.js").AgentTurn} AgentTurn */
/** @typedef {import("./history.js").CaseSummary} CaseSummary */
/** @typedef {import("./history.js").CaseSnapshot} CaseSnapshot */

/**
 * @param {string} path
 * @param {object} body
 * @returns {Promise<AgentTurn>}
 */
async function postTurn(path, body) {
  const response = await fetch(path, {
    method: "POST",
    headers: { Accept: "application/json", "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(60_000),
  });
  if (!response.ok) {
    throw new Error("The agent returned HTTP " + response.status + ". Retry or check the agent service.");
  }

  return readTurn(await response.json());
}

/** @param {any} turn @returns {AgentTurn} */
function readTurn(turn) {
  const brief = turn?.brief;
  if (!turn?.sessionId || typeof turn.sessionId !== "string" || typeof turn.reply !== "string" ||
      !brief || typeof brief.metro !== "string" || typeof brief.block !== "string" ||
      typeof brief.hearingDate !== "string" || typeof brief.summary !== "string" ||
      typeof brief.housingRule !== "string" || typeof brief.memo !== "string" ||
      !Array.isArray(brief.complaints) || !Array.isArray(brief.excluded) ||
      !Array.isArray(brief.relief) || !Array.isArray(brief.nextSteps)) {
    throw new Error("The agent response is missing required brief fields.");
  }
  const replyParts = /** @type {unknown} */ (turn.replyParts);
  if (replyParts != null && (!Array.isArray(replyParts) ||
      !replyParts.every((part) => {
        const citations = /** @type {unknown} */ (part?.citations);
        return typeof part?.text === "string" && Array.isArray(citations) &&
          citations.every((citation) => typeof citation?.kind === "string" && typeof citation.label === "string" &&
            (citation.id === undefined || typeof citation.id === "string"));
      }))) {
    throw new Error("The agent response has invalid reply citations.");
  }
  const activity = /** @type {unknown} */ (turn.activity);
  if (activity != null && (!Array.isArray(activity) ||
      !activity.every((step) => typeof step?.label === "string" && typeof step.detail === "string"))) {
    throw new Error("The agent response has invalid activity details.");
  }
  return turn;
}

/** @type {import("./agent.js").IntakeAgent} */
export const liveAgent = {
  review(intake) {
    return postTurn("/api/intakes", intake);
  },
  async followUp({ sessionId }, question) {
    const turn = await postTurn("/api/intakes/" + encodeURIComponent(sessionId) + "/messages", { question });
    if (turn.sessionId !== sessionId) throw new Error("The agent returned a different intake session.");
    return turn;
  },
};

/** @param {string} path */
function getHistory(path) {
  return fetch(path, {
    headers: { Accept: "application/json" },
    signal: AbortSignal.timeout(15_000),
    cache: "no-store",
  });
}

/** @returns {Promise<CaseSummary[] | null>} */
export async function listSavedCases() {
  const response = await getHistory("/api/intakes");
  if ([404, 405, 501].includes(response.status)) return null;
  if (!response.ok) throw new Error("Couldn’t load saved cases (HTTP " + response.status + ").");
  const { cases } = await response.json();
  if (!Array.isArray(cases) || !cases.every((item) => typeof item?.sessionId === "string" &&
    typeof item.block === "string" && typeof item.hearingDate === "string" && typeof item.updatedAt === "string")) {
    throw new Error("The saved cases response is incomplete.");
  }
  return cases;
}

/** @param {string} sessionId @returns {Promise<CaseSnapshot>} */
export async function loadSavedCase(sessionId) {
  const response = await getHistory("/api/intakes/" + encodeURIComponent(sessionId));
  if (!response.ok) throw new Error("Couldn’t reopen this case (HTTP " + response.status + ").");
  const snapshot = await response.json();
  const turn = readTurn(snapshot?.turn);
  const intake = snapshot.intake;
  if (turn.sessionId !== sessionId || typeof snapshot.updatedAt !== "string" ||
    typeof intake?.block !== "string" || typeof intake.hearingDate !== "string" || typeof intake.description !== "string" ||
    !Array.isArray(snapshot.messages)) {
    throw new Error("The saved case response is incomplete.");
  }
  for (const message of snapshot.messages) {
    if (message?.role === "assistant" && readTurn(message.turn).sessionId === sessionId) continue;
    if (message?.role === "user" && typeof message.text === "string") continue;
    throw new Error("The saved conversation contains an invalid message.");
  }
  return snapshot;
}
