const modes = new Set(["clarify", "triage_summary", "printable_legal_packet", "equity_audit"]);
const urgencyLabels = new Map([["CRITICAL_72H", "Within 72 hours"], ["HIGH_14D", "Within 14 days"]]);
const toolLabels = new Map([
  ["search_habitability_complaints", "Searched city records"],
  ["habitability_evidence_researcher", "Reviewed housing complaints"],
  ["habitability_agent", "Reviewed housing complaints"],
  ["policy_and_tract_researcher", "Reviewed relief and housing rules"],
  ["legal_policy_agent", "Reviewed housing statutes"],
  ["rental_relief_agent", "Screened rental relief programs"],
  ["match_relief_programs_and_statutes", "Checked relief and housing rules"],
  ["evaluate_rental_relief_eligibility", "Screened rental relief eligibility"],
  ["get_applicable_statutes", "Checked housing statutes"],
  ["get_tract_displacement_context", "Retrieved tract context"],
  ["get_neighborhood_context", "Retrieved neighborhood & BYOD context"],
  ["draft_311_inspection_packet", "Drafted a 311 inspection request"],
  ["legal_document_writer_agent", "Drafted printable legal checklist"],
  ["equity_audit_and_fallback_agent", "Ran equity audit / fallback guidance"],
]);

export class CaseNotFoundError extends Error {}

/**
 * @typedef {import("./agent.js").Intake} Intake
 * @typedef {import("./agent.js").AgentTurn} AgentTurn
 * @typedef {import("./agent.js").Brief} Brief
 * @typedef {import("./history.js").CaseMessage} CaseMessage
 * @typedef {import("./history.js").CaseSnapshot} CaseSnapshot
 * @typedef {import("./history.js").CaseSummary} CaseSummary
 */

/** @param {string} path @param {object} [body] */
async function request(path, body) {
  const response = await fetch(path, {
    method: body ? "POST" : "GET",
    headers: { Accept: "application/json", "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(245_000),
  });
  const result = await response.json();
  if (response.status === 404 && path === "/run") throw new CaseNotFoundError("Case not found.");
  if (!response.ok) throw new Error(result?.error ?? "The agent could not complete the request.");
  return result;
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
  throw new Error("The agent’s response formatter did not return a structured case.");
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
    typeof context.byod_open_hpd_buildings === "number" ? "Open HPD buildings (BYOD): " + context.byod_open_hpd_buildings.toLocaleString("en-US") : "",
    typeof context.byod_open_hpd_class_c === "number" ? "Open HPD Class C violations (BYOD): " + context.byod_open_hpd_class_c.toLocaleString("en-US") : "",
    typeof context.byod_conh_buildings === "number" && context.byod_conh_buildings > 0 ? "CONH pilot buildings: " + context.byod_conh_buildings.toLocaleString("en-US") : "",
  ].filter(Boolean).join(" · ");
  return [facts, context.metro_comparison].filter(Boolean).join(". ");
}

/** @param {string | undefined} status @param {"Possible fit" | "Does not fit"} fallback */
function mapReliefStatus(status, fallback) {
  if (status === "Needs more information") return "Needs evidence";
  if (status === "Potential match") return "Possible fit";
  if (status === "Does not match") return "Does not fit";
  return fallback;
}

/** @param {string} base @param {string[] | undefined} missing */
function withMissingInfo(base, missing) {
  const items = Array.isArray(missing) ? missing.filter(Boolean) : [];
  return items.length ? base + " Missing info: " + items.join("; ") + "." : base;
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
    throw new Error("The agent’s response formatter returned an incomplete case.");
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
        id: program.program_name,
        title: program.program_name,
        condition: withMissingInfo(program.fit_summary, program.missing_information),
        status: mapReliefStatus(program.eligibility_status, "Possible fit"),
        agency: program.administering_agency,
        intakeUrl: program.intake_url,
        requiresOpenCase: program.requires_open_habitability_case,
      })),
      ...(data.ineligible_relief_programs ?? []).map((/** @type {any} */ program) => ({
        id: program.program_name,
        title: program.program_name,
        condition: withMissingInfo(program.reason, program.missing_information),
        status: mapReliefStatus(program.eligibility_status, "Does not fit"),
        intakeUrl: program.intake_url || undefined,
      })),
    ];
    if (!document?.tenant_checklist_items?.length && Array.isArray(data.personalized_action_plan) && data.personalized_action_plan.length) {
      brief.nextSteps = data.personalized_action_plan;
    }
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

/** @param {string} sessionId @param {string} text @param {Intake} intake @param {AgentTurn} [previous] */
async function run(sessionId, text, intake, previous) {
  const events = await request("/run", { sessionId, text });
  return mapTurn(sessionId, intake, events, previous);
}

export function createAdkAgent() {
  return {
    /** @param {Intake} intake */
    async review(intake) {
      const session = await request("/api/cases", intake);
      if (typeof session?.id !== "string" || !session.id) throw new Error("ADK did not return a session ID.");
      const message = "Street block: " + intake.block + "\nHearing date: " + (intake.hearingDate || "Unknown") +
        "\nTenant's account: " + intake.description;
      return run(session.id, message, intake);
    },
    /** @param {AgentTurn} current @param {string} question @param {Intake} intake */
    followUp(current, question, intake) {
      return run(current.sessionId, question, intake, current);
    },
    /** @returns {Promise<CaseSummary[]>} */
    async listCases() {
      const result = await request("/api/cases");
      return result.cases;
    },
    /** @param {string} id @returns {Promise<CaseSnapshot>} */
    async loadCase(id) {
      const { intake, events } = await request("/api/cases/" + encodeURIComponent(id));
      /** @type {Map<string, any[]>} */
      const invocations = new Map();
      for (const event of events) {
        if (!event.invocationId) continue;
        const group = invocations.get(event.invocationId) ?? [];
        group.push(event);
        invocations.set(event.invocationId, group);
      }

      /** @type {CaseMessage[]} */
      const messages = [];
      /** @type {AgentTurn | undefined} */
      let turn;
      for (const group of invocations.values()) {
        const formatted = group.some((event) => event.actions?.stateDelta?.ui_payload != null ||
          event.author === "ui_response_formatter" && event.content?.parts?.some((/** @type {any} */ part) => part.text));
        if (!formatted) continue;
        const next = mapTurn(id, intake, group, turn);
        if (turn) {
          const text = group.find((event) => event.author === "user")?.content?.parts?.[0]?.text;
          if (text) messages.push({ role: "user", text });
        }
        turn = { ...next, activity: next.activity ?? turn?.activity };
        messages.push({ role: "assistant", turn });
      }
      if (!turn) throw new Error("This case has no completed review.");
      return { intake, turn, messages };
    },
  };
}
