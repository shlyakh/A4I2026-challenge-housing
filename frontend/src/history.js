/** @typedef {import("./agent.js").Intake} Intake */
/** @typedef {import("./agent.js").AgentTurn} AgentTurn */
/** @typedef {{ role: "user", text: string } | { role: "assistant", turn: AgentTurn }} CaseMessage */
/** @typedef {{ intake: Intake, turn: AgentTurn, messages: CaseMessage[], updatedAt: string }} CaseSnapshot */
/** @typedef {{ sessionId: string, block: string, hearingDate: string, updatedAt: string }} CaseSummary */

const storageKey = "housing-navigator-demo-cases-v1";
const limit = 25;

/** @param {boolean} isDemo */
export function createRecentCases(isDemo) {
  /** @type {Map<string, CaseSnapshot>} */
  const cases = new Map();
  if (isDemo) {
    try {
      const saved = JSON.parse(sessionStorage.getItem(storageKey) ?? "[]");
      if (Array.isArray(saved)) {
        for (const item of saved.slice(0, limit)) {
          if (item?.turn?.sessionId && item?.intake && Array.isArray(item?.messages)) {
            cases.set(item.turn.sessionId, item);
          }
        }
      }
    } catch {
      // The workspace can still keep cases in memory if browser storage is unavailable.
    }
  }

  const newest = () => [...cases.values()].sort((first, second) => second.updatedAt.localeCompare(first.updatedAt));

  return {
    /** @param {CaseSnapshot} snapshot */
    save(snapshot) {
      cases.set(snapshot.turn.sessionId, snapshot);
      const sorted = newest();
      for (const expired of sorted.slice(limit)) cases.delete(expired.turn.sessionId);
      if (isDemo) {
        try {
          sessionStorage.setItem(storageKey, JSON.stringify(sorted.slice(0, limit)));
        } catch {
          // Keep the current tab's in-memory history when storage is full.
        }
      }
    },
    /** @param {string} id */
    find(id) {
      return cases.get(id);
    },
    latest() {
      return newest()[0];
    },
    /** @returns {CaseSummary[]} */
    list() {
      return newest().map(({ intake, turn, updatedAt }) => ({
        sessionId: turn.sessionId,
        block: intake.block,
        hearingDate: intake.hearingDate,
        updatedAt,
      }));
    },
  };
}
