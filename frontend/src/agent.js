/**
 * @typedef {{ block: string, hearingDate: string, description: string }} Intake
 * @typedef {{ id: string, title: string, block: string, detail: string, sourceUrl?: string }} Complaint
 * @typedef {{ title: string, condition: string, status: 'Possible fit' | 'Needs evidence', agency?: string, intakeUrl?: string }} ReliefOption
 * @typedef {{
 *   metro: string,
 *   block: string,
 *   hearingDate: string,
 *   summary: string,
 *   complaints: Complaint[],
 *   excluded: { id: string, reason: string }[],
 *   relief: ReliefOption[],
 *   housingRule: string,
 *   housingRuleCitation?: string,
 *   housingRuleUrl?: string,
 *   tractContext?: string,
 *   nextSteps: string[],
 *   memo: string
 * }} Brief
 * @typedef {{ sessionId: string, reply: string, brief: Brief }} AgentTurn
 * @typedef {{
 *   review: (intake: Intake) => Promise<AgentTurn>,
 *   followUp: (sessionId: string, question: string) => Promise<AgentTurn>,
 *   reset: (sessionId: string) => void
 * }} IntakeAgent
 */

export const examples = [
  {
    label: "No heat · open 311 match",
    intake: {
      block: "400 block of Demo Street",
      hearingDate: "2026-12-14",
      description: "The apartment has had no heat for two weeks. The tenant notified the landlord, and the nonpayment hearing is Monday.",
    },
  },
  {
    label: "Mold · no open match",
    intake: {
      block: "800 block of Sample Avenue",
      hearingDate: "",
      description: "There is mold around the bedroom window after a leak. The tenant reports overdue rent and hasn’t made a 311 report.",
    },
  },
];

const sampleComplaints = [
  {
    id: "SAMPLE-311-1042",
    title: "Insufficient heat reported",
    block: examples[0].intake.block,
    detail: "A residential heating complaint on the same block is open in this fictional example.",
  },
  {
    id: "SAMPLE-311-1097",
    title: "Intermittent boiler outage",
    block: examples[0].intake.block,
    detail: "A second open residential complaint describes heat loss after a boiler outage.",
  },
];

/** @param {Intake} intake @returns {Brief} */
function createBrief(intake) {
  const hasExampleMatch =
    intake.block.trim().toLowerCase() === examples[0].intake.block.toLowerCase() &&
    intake.description.trim() === examples[0].intake.description;
  const summary = hasExampleMatch
    ? "Two open residential complaints support a heating issue on the block. The attorney still needs evidence about the tenant’s unit."
    : "This mock case has no open 311 match. Gather evidence from the tenant and review assistance options that accept other documentation.";
  const nextSteps = [
    "Ask for photos, dates, and written notices sent to the landlord.",
    hasExampleMatch
      ? "Check which documents the relief program accepts as proof of the tenant’s own case."
      : "Ask whether the tenant has an inspection report or needs help drafting a 311 request.",
    "Confirm the hearing deadline and route the brief to the attorney.",
  ];

  return {
    metro: "San Francisco, CA",
    block: intake.block.trim(),
    hearingDate: intake.hearingDate,
    summary,
    complaints: hasExampleMatch ? sampleComplaints : [],
    excluded: hasExampleMatch ? [
      { id: "SAMPLE-311-0901", reason: "Closed after a boiler repair" },
      { id: "SAMPLE-311-0934", reason: "Commercial property" },
      { id: "SAMPLE-311-0992", reason: "Inspection found no violation" },
    ] : [],
    relief: [
      {
        title: "Sample emergency rent assistance",
        condition: "Review rent arrears, household documents, and application deadlines with the program.",
        status: "Possible fit",
      },
      {
        title: "Sample habitability assistance",
        condition: "The program requires proof of an open habitability case tied to the household.",
        status: "Needs evidence",
      },
    ],
    housingRule: "For the live demo, cite the applicable local housing rule and link to its source. Ask the attorney to review how it applies.",
    nextSteps,
    memo: "The tenant reports: " + intake.description.trim() + " " + summary + " Confirm the timeline, collect unit-level documentation, and review assistance eligibility with the tenant.",
  };
}

/** @param {Brief} brief @param {string} question */
function answerFollowUp(brief, question) {
  const topic = question.toLowerCase();
  if (/excluded?|reject|closed|commercial|violation/.test(topic)) {
    return brief.excluded.length
      ? brief.excluded.map(({id, reason}) => id + " — " + reason + ".").join(" ")
      : "There are no example matches to exclude for this case. A missing match leaves the tenant’s report open for review.";
  }
  if (/program|rent|relief|money|fund/.test(topic)) {
    return brief.relief.map(({title, condition}) => title + ": " + condition).join(" ");
  }
  if (/proof|missing|evidence|collect|document|next/.test(topic)) {
    return brief.nextSteps.join(" ");
  }
  return "This is a simulated response. Try asking why records were excluded, which relief option might fit, or what evidence to collect next.";
}

const pause = () => new Promise((resolve) => setTimeout(resolve, 350));

/** @type {Map<string, Brief>} */
const sessions = new Map();

/** @type {IntakeAgent} */
export const mockAgent = {
  async review(intake) {
    await pause();
    const brief = createBrief(intake);
    const sessionId = crypto.randomUUID();
    sessions.set(sessionId, brief);
    const reply = brief.complaints.length
      ? "Start by gathering written heating notices and any inspection records for the tenant’s unit."
      : "Ask the tenant for photos, written notices, or an inspection report while you review possible assistance.";
    return { sessionId, reply, brief };
  },
  async followUp(sessionId, question) {
    await pause();
    const brief = sessions.get(sessionId);
    if (!brief) throw new Error("Review the intake to start a new session.");
    return { sessionId, reply: answerFollowUp(brief, question), brief };
  },
  reset(sessionId) {
    sessions.delete(sessionId);
  },
};
