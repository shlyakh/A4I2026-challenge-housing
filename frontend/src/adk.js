import { newCaseId } from "./agent.js";

const appName = "housing_navigator";
const modes = new Set(["clarify", "triage_summary", "printable_legal_packet", "equity_audit"]);
const urgencyLabels = new Map([["CRITICAL_72H", "Within 72 hours"], ["HIGH_14D", "Within 14 days"]]);
const toolLabels = new Map([
  ["search_habitability_complaints", "Searched city records"],
  ["match_relief_programs_and_statutes", "Checked relief and housing rules"],
  ["get_tract_displacement_context", "Retrieved tract context"],
  ["draft_311_inspection_packet", "Drafted a 311 inspection request"],
]);

/**
 * @typedef {import("./agent.js").Intake} Intake
 * @typedef {import("./agent.js").AgentTurn} AgentTurn
 * @typedef {import("./agent.js").Brief} Brief
 * @typedef {import("./agent.js").IntakeAgent} IntakeAgent
 */

/** @param {string} path @param {object} body */
async function post(path, body) {
  const response = await fetch(path, {
    method: "POST",
    headers: { Accept: "application/json", "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(120_000),
  });
  if (!response.ok) throw new Error("The ADK service returned HTTP " + response.status + ".");
  return response.json();
}

/** @param {string} text */
function parsePayload(text) {
  try {
    return JSON.parse(text);
  } catch {
    throw new Error("The ADK response formatter returned invalid JSON.");
  }
}

/** @param {any[]} events */
function readPayload(events) {
  if (!Array.isArray(events)) throw new Error("The ADK service returned an invalid event list.");
  for (const event of [...events].reverse()) {
    if (event?.errorCode) throw new Error("ADK reported a failed agent turn.");
    const stored = event?.actions?.stateDelta?.ui_payload;
    if (stored != null) return typeof stored === "string" ? parsePayload(stored) : stored;
    if (event?.author === "ui_response_formatter" && !event.partial) {
      const text = event.content?.parts?.find((/** @type {any} */ part) => part.text && !part.thought)?.text;
      if (text) return parsePayload(text);
    }
  }
  throw new Error("Gary’s response formatter did not return a structured case.");
}

/** @param {any[]} events */
function readActivity(events) {
  const steps = new Map();
  for (const event of events) {
    for (const part of event?.content?.parts ?? []) {
      const result = part.functionResponse;
      const label = toolLabels.get(result?.name);
      if (label) {
        const failed = result.response?.error ?? result.response?.result?.error;
        steps.set(label, { label, detail: failed ? "The tool reported an error." : "The tool returned a result." });
      }
    }
  }
  return [...steps.values()];
}

/** @param {any} context */
function describeTract(context) {
  if (!context) return undefined;
  const facts = [
    context.county_name,
    typeof context.severe_rent_burden_pct === "number" ? "Census estimate of severe rent burden: " + context.severe_rent_burden_pct + "%" : "",
    typeof context.median_gross_rent_usd === "number" ? "Census estimate of median gross rent: $" + context.median_gross_rent_usd.toLocaleString("en-US") : "",
    typeof context.annual_filings_modeled === "number" ? "Modeled annual eviction filings: " + context.annual_filings_modeled.toLocaleString("en-US") : "",
  ].filter(Boolean).join(" · ");
  return [facts, context.metro_comparison].filter(Boolean).join(". ");
}

/**
 * @param {string} sessionId
 * @param {Intake} intake
 * @param {any[]} events
 * @param {AgentTurn} [previous]
 * @returns {AgentTurn}
 */
function mapTurn(sessionId, intake, events, previous) {
  const payload = readPayload(events);
  if (!modes.has(payload?.mode) || typeof payload.metro_area !== "string" ||
      typeof payload.summary_for_paralegal !== "string") {
    throw new Error("Gary’s response formatter returned an incomplete case.");
  }

  const data = payload.mode === "triage_summary" ? payload.details : null;
  const document = payload.printable_document;
  const questions = payload.clarifying_questions ?? [];
  const reply = payload.summary_for_paralegal;
  const prior = previous?.brief;
  /** @type {Brief} */
  const brief = {
    metro: payload.metro_area,
    block: intake.block,
    hearingDate: intake.hearingDate,
    summary: !prior || data || prior.evidenceStatus === "pending" ? reply : prior.summary,
    urgency: urgencyLabels.get(payload.urgency_tier) ?? prior?.urgency,
    evidenceStatus: prior?.evidenceStatus ?? "pending",
    complaints: prior?.complaints ?? [],
    excluded: prior?.excluded ?? [],
    relief: prior?.relief ?? [],
    housingRule: prior?.housingRule ?? "",
    statutes: prior?.statutes ?? [],
    tractContext: prior?.tractContext,
    tractGeoid: prior?.tractGeoid,
    evidentiaryBoundary: prior?.evidentiaryBoundary,
    nextSteps: document?.tenant_checklist_items?.map((/** @type {any} */ item) => item.step) ?? prior?.nextSteps ?? [],
    memo: document?.attorney_brief_markdown ?? prior?.memo ?? "",
    tenantHandout: document?.tenant_handout_markdown ?? prior?.tenantHandout,
    checklist: document?.tenant_checklist_items ?? prior?.checklist,
  };
  if (data) {
    brief.evidenceStatus = typeof data.has_open_habitability_evidence === "boolean" || data.silent_distress_alert || data.corroborated_311?.length
      ? "complete" : "pending";
    brief.complaints = (data.corroborated_311 ?? []).map((/** @type {any} */ record) => ({
      id: record.request_id,
      title: record.raw_complaint_type,
      block: record.block_address,
      detail: record.narrative_excerpt,
      inspectionStatus: record.inspection_status,
    }));
    brief.excluded = (data.excluded_decoys ?? []).map((/** @type {any} */ record) => ({
      id: record.request_id,
      reason: record.exclusion_reason,
      isPlantedDecoy: record.is_planted_decoy,
    }));
    brief.relief = [
      ...(data.eligible_relief_programs ?? []).map((/** @type {any} */ program) => ({
        id: program.program_name, title: program.program_name, condition: program.fit_summary,
        status: "Possible fit", agency: program.administering_agency, intakeUrl: program.intake_url,
        requiresOpenCase: program.requires_open_habitability_case,
      })),
      ...(data.ineligible_relief_programs ?? []).map((/** @type {any} */ program) => ({
        id: program.program_name, title: program.program_name, condition: program.reason, status: "Does not fit",
      })),
    ];
    brief.statutes = (data.statutes ?? []).map((/** @type {any} */ rule) => ({
      citation: rule.code_citation, title: rule.ordinance_title, rule: rule.plain_english_rule,
    }));
    brief.tractGeoid = data.tract_context?.census_tract_geoid;
    brief.tractContext = describeTract(data.tract_context);
    brief.evidentiaryBoundary = data.evidentiary_boundary;
  }

  const activity = readActivity(events);
  const firstQuestion = questions[0];
  const choices = (firstQuestion?.quick_replies ?? []).map((/** @type {string} */ answer) => ({
    label: answer, prompt: firstQuestion.question + " " + answer,
  }));
  const actions = (payload.suggested_next_actions ?? []).map((/** @type {string} */ label) => ({ label, prompt: label }));
  return {
    sessionId,
    reply,
    brief,
    replyParts: [
      { text: reply, citations: [] },
      ...questions.map((/** @type {any} */ item) => ({ text: item.question, citations: [] })),
    ],
    suggestions: choices.length ? choices.slice(0, 4) : actions.slice(0, 4),
    activity: activity.length ? activity : undefined,
  };
}

/** @returns {IntakeAgent} */
export function createAdkAgent() {
  /** @type {string | undefined} */
  let userId;
  /** @type {Map<string, Intake>} */
  const intakes = new Map();

  /** @param {string} activeUserId @param {string} sessionId @param {string} text @param {Intake} intake @param {AgentTurn} [previous] */
  async function run(activeUserId, sessionId, text, intake, previous) {
    const events = await post("/run", {
      appName, userId: activeUserId, sessionId, newMessage: { role: "user", parts: [{ text }] },
    });
    return mapTurn(sessionId, intake, events, previous);
  }

  return {
    async review(intake) {
      userId ??= "preview-" + newCaseId();
      const session = await post("/apps/" + appName + "/users/" + userId + "/sessions", {});
      if (typeof session?.id !== "string" || !session.id) throw new Error("ADK did not return a session ID.");
      const message = "Street block: " + intake.block + "\nHearing date: " + (intake.hearingDate || "Unknown") +
        "\nTenant's account: " + intake.description;
      const turn = await run(userId, session.id, message, intake);
      intakes.set(turn.sessionId, intake);
      return turn;
    },
    followUp(current, question) {
      const intake = intakes.get(current.sessionId);
      if (!userId || !intake) throw new Error("This ADK preview session has ended. Start a new intake.");
      return run(userId, current.sessionId, question, intake, current);
    },
  };
}
