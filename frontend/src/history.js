/** @typedef {import("./agent.js").Intake} Intake */
/** @typedef {import("./agent.js").AgentTurn} AgentTurn */
/** @typedef {{ role: "user", text: string } | { role: "assistant", turn: AgentTurn }} CaseMessage */
/** @typedef {{ intake: Intake, turn: AgentTurn, messages: CaseMessage[] }} CaseSnapshot */
/** @typedef {{ sessionId: string, block: string, hearingDate: string, updatedAt: string }} CaseSummary */

export {};
