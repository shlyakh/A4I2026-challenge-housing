/** @typedef {import("./agent.js").AgentTurn} AgentTurn */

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

  const turn = await response.json();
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
  async followUp(sessionId, question) {
    const turn = await postTurn("/api/intakes/" + encodeURIComponent(sessionId) + "/messages", { question });
    if (turn.sessionId !== sessionId) throw new Error("The agent returned a different intake session.");
    return turn;
  },
  reset() {
    // The frontend drops its reference. The backend owns session retention.
  },
};
