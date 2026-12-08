/**
 * @typedef {{ block: string, hearingDate: string, description: string }} Intake
 * @typedef {{ id: string, title: string, block: string, detail: string, inspectionStatus?: string, sourceUrl?: string }} Complaint
 * @typedef {{ id?: string, title: string, condition: string, status: 'Possible fit' | 'Needs evidence' | 'Does not fit', agency?: string, requiresOpenCase?: boolean, sourceUrl?: string, intakeUrl?: string }} ReliefOption
 * @typedef {{ kind: 'complaint' | 'excluded' | 'program' | 'statute' | 'tract', id?: string, label: string }} Citation
 * @typedef {{ text: string, citations: Citation[] }} ReplyPart
 * @typedef {{ label: string, detail: string }} ActivityStep
 * @typedef {{
 *   metro: string,
 *   block: string,
 *   hearingDate: string,
 *   summary: string,
 *   evidenceStatus?: "pending" | "complete",
 *   urgency?: string,
 *   complaints: Complaint[],
 *   excluded: { id: string, reason: string, isPlantedDecoy?: boolean }[],
 *   relief: ReliefOption[],
 *   housingRule: string,
 *   housingRuleCitation?: string,
 *   housingRuleUrl?: string,
 *   statutes?: { citation: string, title: string, rule: string }[],
 *   tractContext?: string,
 *   tractGeoid?: string,
 *   tractSources?: { label: string, url?: string }[],
 *   evidentiaryBoundary?: string,
 *   nextSteps: string[],
 *   memo: string,
 *   tenantHandout?: string,
 *   checklist?: { step: string, deadline: string, owner: string }[]
 * }} Brief
 * @typedef {{ sessionId: string, reply: string, brief: Brief, replyParts?: ReplyPart[], activity?: ActivityStep[], suggestions?: { label: string, prompt: string }[] }} AgentTurn
 * @typedef {{
 *   review: (intake: Intake) => Promise<AgentTurn>,
 *   followUp: (current: AgentTurn, question: string) => Promise<AgentTurn>,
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

export const adkExamples = [
  {
    label: "NYC · Peeling bathroom paint",
    intake: {
      block: "100 Block Avon Place, New York, NY",
      hearingDate: "",
      description: "The tenant reports peeling paint on the bathroom ceiling after a leak. They notified the landlord two weeks ago and have an eviction hearing coming up.",
    },
  },
];

export function newCaseId() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

const sampleComplaints = [
  {
    id: "SAMPLE-311-1042",
    title: "Insufficient heat reported",
    block: examples[0].intake.block,
    inspectionStatus: "Open residential complaint",
    detail: "A residential heating complaint on the same block is open in this fictional example.",
  },
  {
    id: "SAMPLE-311-1097",
    title: "Intermittent boiler outage",
    block: examples[0].intake.block,
    inspectionStatus: "Open residential complaint",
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
        id: "sample-emergency-rent",
        title: "Sample emergency rent assistance",
        condition: "Review rent arrears, household documents, and application deadlines with the program.",
        status: "Possible fit",
      },
      {
        id: "sample-habitability",
        title: "Sample habitability assistance",
        condition: "The program requires proof of an open habitability case tied to the household.",
        status: "Needs evidence",
      },
    ],
    housingRule: "For the live demo, cite the applicable local housing rule and link to its source. Ask the attorney to review how it applies.",
    tractContext: "The live brief will show Census rent-burden estimates and label modeled annual eviction filings.",
    nextSteps,
    memo: "The tenant reports: " + intake.description.trim() + " " + summary + " Confirm the timeline, collect unit-level documentation, and review assistance eligibility with the tenant.",
  };
}

/** @param {Brief} brief @param {string} question @returns {ReplyPart[]} */
function answerFollowUp(brief, question) {
  const topic = question.toLowerCase();
  if (/excluded?|reject|closed|commercial|violation/.test(topic)) {
    return brief.excluded.length
      ? brief.excluded.map(({id, reason}) => ({
          text: reason + ".",
          citations: [{ kind: "excluded", id, label: id }],
        }))
      : [{ text: "There are no example matches to exclude for this case. The tenant’s report still needs review.", citations: [] }];
  }
  if (/program|rent|relief|money|fund/.test(topic)) {
    return brief.relief.map(({ id, title, condition }) => ({
      text: condition,
      citations: [{ kind: "program", id, label: title }],
    }));
  }
  if (/proof|missing|evidence|collect|document|next/.test(topic)) {
    return [{ text: brief.nextSteps.join(" "), citations: [] }];
  }
  return [{ text: "Try asking why records were excluded, which relief option might fit, or what evidence to collect next.", citations: [] }];
}

const pause = () => new Promise((resolve) => setTimeout(resolve, 350));

/** @type {IntakeAgent} */
export const mockAgent = {
  async review(intake) {
    await pause();
    const brief = createBrief(intake);
    const sessionId = newCaseId();
    /** @type {ReplyPart[]} */
    const replyParts = brief.complaints.length
      ? [
          { text: "I found two sample heating complaints on this block.",
            citations: brief.complaints.map(({ id }) => ({ kind: "complaint", id, label: id })) },
          { text: "Start by gathering written heating notices and any inspection records for the tenant’s unit.", citations: [] },
        ]
      : [{ text: "Ask the tenant for photos, written notices, or an inspection report while you review possible assistance.", citations: [] }];
    const activity = [
      { label: "Searched city records", detail: brief.complaints.length ? "Found 2 open residential complaints on the block." : "Found no open match in the sample records." },
      { label: "Reviewed exclusions", detail: brief.excluded.length ? "Excluded 3 records based on property type or inspection outcome." : "No sample records were excluded." },
      { label: "Checked relief requirements", detail: "Reviewed 2 sample programs and flagged where the case needs more evidence." },
    ];
    return { sessionId, reply: replyParts.map(({ text }) => text).join(" "), replyParts, brief, activity };
  },
  async followUp(current, question) {
    await pause();
    const { sessionId, brief } = current;
    const replyParts = answerFollowUp(brief, question);
    return { sessionId, reply: replyParts.map(({ text }) => text).join(" "), replyParts, brief };
  },
};
