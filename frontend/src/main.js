import { CaseNotFoundError, createAdkAgent } from "./adk.js";
import { createTriageMap } from "./triage-map.js";
import "./theme.js";

/** @typedef {import("./agent.js").AgentTurn} AgentTurn */
/** @typedef {import("./agent.js").Intake} Intake */
/** @typedef {import("./agent.js").Brief} Brief */
/** @typedef {import("./agent.js").LegalPacket} LegalPacket */
/** @typedef {import("./agent.js").EquityAudit} EquityAudit */
/** @typedef {import("./history.js").CaseSnapshot} CaseSnapshot */
/** @typedef {import("./history.js").CaseSummary} CaseSummary */
/** @typedef {"open" | "excluded" | "relief" | "statutes"} EvidenceSection */
/** @typedef {"review" | "follow-up" | "history" | null} PendingOperation */

const agent = createAdkAgent();

/** @param {string} id */
function byId(id) {
  const element = document.getElementById(id);
  if (!element) throw new Error("Missing interface element: " + id);
  return element;
}

/**
 * @template {keyof HTMLElementTagNameMap} Tag
 * @param {Tag} tag
 * @param {string} [style]
 * @param {string} [text]
 * @returns {HTMLElementTagNameMap[Tag]}
 */
function node(tag, style, text) {
  const element = document.createElement(tag);
  if (style) element.className = style;
  if (text) element.textContent = text;
  return element;
}

/** @param {string} label @param {string} style @param {() => void} action */
function button(label, style, action) {
  const element = node("button", style, label);
  element.type = "button";
  element.addEventListener("click", action);
  return element;
}

const intakeForm = /** @type {HTMLFormElement} */ (byId("intake-form"));
const block = /** @type {HTMLInputElement} */ (byId("block"));
const hearing = /** @type {HTMLInputElement} */ (byId("hearing-date"));
const property = /** @type {HTMLSelectElement} */ (byId("property-type"));
const description = /** @type {HTMLTextAreaElement} */ (byId("description"));
const review = /** @type {HTMLButtonElement} */ (byId("review-intake"));
const question = /** @type {HTMLInputElement} */ (byId("question"));
const send = /** @type {HTMLButtonElement} */ (byId("send-question"));
const newButtons = [byId("new-intake"), byId("another-intake")].map(element => /** @type {HTMLButtonElement} */ (element));
const historyList = byId("history-list");
const messages = byId("messages");
const intakeStatus = byId("intake-status");
const chatStatus = byId("chat-status");
const suggestions = byId("suggestions");
const tabs = byId("evidence-tabs");
const evidenceContent = byId("evidence-content");
const stageIntake = byId("stage-intake");
const stageTriage = byId("stage-triage");

/** @type {AgentTurn | null} */
let turn = null;
/** @type {Intake | null} */
let activeIntake = null;
/** @type {CaseSummary[]} */
let saved = [];
/** @type {EvidenceSection} */
let section = "open";
/** @type {string | null} */
let selected = null;
/** @type {PendingOperation} */
let pending = null;
let waitNotice = 0;
let turns = 0;
let historyRequest = 0;

const map = createTriageMap(id => selectEvidence(id, true));
const urgency = {
  CRITICAL_72H: {label: "Critical · ≤72h", className: "critical"},
  HIGH_14D: {label: "High · ≤14d", className: "warning"},
  STANDARD: {label: "Standard", className: "neutral"},
  UNKNOWN: {label: "Date unknown", className: "neutral"},
};
const nycDate = new Intl.DateTimeFormat("en-CA", { day: "2-digit", month: "2-digit", year: "numeric", timeZone: "America/New_York" });
const historyDate = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", timeZone: "America/New_York" });
const historyTime = new Intl.DateTimeFormat("en-US", { hour: "numeric", minute: "2-digit", timeZone: "America/New_York" });

/** @param {string} date @param {string} [tier] */
function urgencyFor(date, tier) {
  if (tier && tier !== "UNKNOWN" && Object.hasOwn(urgency, tier)) return urgency[/** @type {keyof typeof urgency} */ (tier)];
  if (!date) return urgency.UNKNOWN;
  const days = (Date.parse(date) - Date.parse(nycDate.format(new Date()))) / 86_400_000;
  return days <= 3 ? urgency.CRITICAL_72H : days <= 14 ? urgency.HIGH_14D : urgency.STANDARD;
}

/** @param {HTMLElement} target @param {string} date @param {string} [tier] */
function setUrgency(target, date, tier) {
  const status = urgencyFor(date, tier);
  target.className = "tag " + status.className;
  target.textContent = status.label;
}

/** @param {string} date */
function hearingLabel(date) {
  if (!date) return "Hearing date unknown";
  const parsed = new Date(date + "T00:00:00");
  return "Hearing " + new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric" }).format(parsed);
}

/** @param {string} id @param {string} text */
function status(id, text) {
  const element = byId(id);
  element.textContent = text;
  element.hidden = !text;
}

function updateControls() {
  const busy = pending !== null;
  for (const input of [block, hearing, property, description, review, ...newButtons]) input.disabled = busy;
  for (const entry of historyList.querySelectorAll("button")) entry.disabled = busy;
  review.textContent = pending === "review" ? "Reviewing case…" : "Review case & open 3D triage";
  question.disabled = send.disabled = busy || !turn;
  for (const reply of messages.querySelectorAll("button")) {
    if (reply.hasAttribute("data-quick-reply")) reply.disabled = busy || reply.closest(".message") !== messages.lastElementChild;
  }
  for (const action of suggestions.querySelectorAll("button")) action.disabled = busy;
  intakeForm.setAttribute("aria-busy", String(pending === "review"));
  byId("chat-form").setAttribute("aria-busy", String(pending === "follow-up"));
}

/** @param {PendingOperation} operation */
function setPending(operation) {
  window.clearTimeout(waitNotice);
  pending = operation;
  updateControls();
  intakeStatus.textContent = operation === "review" ? "Reviewing housing records and checking relief options…" : "";
  chatStatus.textContent = operation === "follow-up" ? "Reviewing your question…" : "";
  if (operation === "review" || operation === "follow-up") {
    const progress = operation === "review" ? intakeStatus : chatStatus;
    waitNotice = window.setTimeout(() => {
      progress.textContent = "Still reviewing. Keep this tab open while the review finishes.";
    }, 15_000);
  }
}

/** @param {string} date @param {string} descriptionText */
function showIntake(date = "", descriptionText = "") {
  turn = null;
  activeIntake = null;
  turns = 0;
  section = "open";
  selected = null;
  map.reset();
  intakeForm.reset();
  hearing.value = date;
  description.value = descriptionText;
  messages.replaceChildren();
  suggestions.replaceChildren();
  question.value = "";
  stageIntake.hidden = false;
  stageTriage.hidden = true;
  byId("step-intake").setAttribute("aria-current", "step");
  byId("step-triage").removeAttribute("aria-current");
  setUrgency(byId("urgency-preview"), hearing.value);
  status("intake-error", "");
  status("chat-error", "");
  renderHistory();
  renderMemory();
  updateControls();
}

/** @param {CaseSnapshot} snapshot */
function showCase({ intake, turn: next, messages: entries }) {
  turn = next;
  activeIntake = intake;
  turns = entries.filter(entry => entry.role === "assistant").length;
  section = "open";
  selected = null;
  map.reset();
  messages.replaceChildren();
  question.value = "";
  stageTriage.hidden = false;
  stageIntake.hidden = true;
  byId("step-triage").setAttribute("aria-current", "step");
  byId("step-intake").removeAttribute("aria-current");
  status("chat-error", "");
  for (const entry of entries) {
    if (entry.role === "assistant") appendTurn(entry.turn);
    else appendUserMessage(entry.text);
  }
  renderCase();
  byId("case-title").focus({ preventScroll: true });
  window.scrollTo(0, 0);
}

/** @param {string} label @param {string} prompt @param {boolean} quickReply */
function promptButton(label, prompt, quickReply) {
  const element = button(label, "suggestion", () => void sendQuestion(prompt));
  if (quickReply) element.dataset.quickReply = "";
  return element;
}

/** @param {string} text */
function appendUserMessage(text) {
  const message = node("article", "message user");
  message.append(node("strong", "message-label", "You"), node("p", "claim", text));
  messages.append(message);
  return message;
}

/** @param {AgentTurn} result */
function appendTurn(result) {
  const message = node("article", "message assistant");
  message.append(node("strong", "message-label", "Housing Navigator"), node("p", "claim", result.reply));
  for (const item of result.questions ?? []) {
    const prompt = node("div", "clarifying-question");
    const quickReplies = node("div", "suggestions");
    prompt.append(node("p", "claim", item.question));
    for (const reply of item.quickReplies) {
      quickReplies.append(promptButton(reply, item.question + " " + reply, true));
    }
    if (quickReplies.childElementCount) prompt.append(quickReplies);
    message.append(prompt);
  }
  if (result.packet) message.append(renderPacket(result.packet, false));
  if (result.equityAudit) message.append(renderAudit(result.equityAudit));
  if (result.activity?.length) {
    const activity = node("details", "activity");
    const list = node("ul", "activity-list");
    for (const step of result.activity) {
      list.append(node("li", "", step.label + (step.failed ? " · Couldn’t complete" : "")));
    }
    activity.append(node("summary", "", "What the agent checked"), list);
    message.append(activity);
  }
  messages.append(message);
  messages.scrollTop = messages.scrollHeight;
}

/** @param {number | null | undefined} value @param {string} suffix */
function metric(value, suffix = "") {
  return typeof value === "number" ? new Intl.NumberFormat("en-US", {maximumFractionDigits: 1}).format(value) + suffix : "—";
}

/** @param {EquityAudit} audit */
function renderAudit(audit) {
  const block = node("section", "response-detail");
  const cards = node("div", "audit-cohorts");
  const names = { selected_tracts: "Selected tracts", metro_baseline: "Metro baseline", silent_distress_unselected: "Silent distress tracts" };
  for (const group of audit.cohorts ?? []) {
    const cohort = node("article", "evidence-card");
    const title = names[/** @type {keyof typeof names} */ (group.cohort)] ?? group.cohort;
    cohort.append(node("h4", "", title));
    cohort.append(metricList([
      ["Tracts", metric(group.tract_count)],
      ["Severe rent burden (ACS)", metric(group.avg_severe_rent_burden_pct, "%")],
      ["Avg. open 311", metric(group.avg_open_res_311)],
      ["Avg. filings [Modeled]", metric(group.avg_annual_filings_modeled)],
    ]));
    cards.append(cohort);
  }
  block.append(node("h3", "", "Equity audit"), cards, node("p", "claim", audit.key_finding));
  if (audit.outreach_recommendation) block.append(node("p", "record-detail", "Outreach: " + audit.outreach_recommendation));
  return block;
}

/** @param {string} content */
function packetText(content) {
  const body = node("div", "packet-copy");
  for (const line of content.split(/\r?\n/).map(line => line.trim()).filter(Boolean)) {
    const heading = /^#{1,6} +(.+)$/.exec(line);
    const item = /^[-*] (\[[ xX]\] )?(.+)$/.exec(line);
    const text = (heading?.[1] ?? item?.[2] ?? line).replace(/\*\*(.+?)\*\*/g, "$1");
    body.append(node(heading ? "h4" : "p", item ? "packet-item" : "", (item?.[1] ? "□ " : item ? "• " : "") + text));
  }
  return body;
}

/** @param {LegalPacket} packet @param {boolean} printing */
function renderPacket(packet, printing) {
  const panel = node("section", "response-detail");
  const list = node("ul", "checklist");
  for (const item of packet.tenant_checklist_items ?? []) {
    const step = node("li", "", item.step);
    step.append(node("p", "record-meta", [item.owner, item.deadline].filter(Boolean).join(" · ")));
    list.append(step);
  }
  panel.append(node("h3", "", packet.title || "Printable legal packet"));
  if (packet.writing_standard) panel.append(node("p", "record-meta", packet.writing_standard));
  if (!printing) {
    panel.append(button("Print legal packet", "button secondary print-button", () => {
      byId("print-packet").replaceChildren(renderPacket(packet, true));
      window.print();
    }));
  }
  if (list.childElementCount) panel.append(node("h4", "", "Tenant action checklist"), list);
  if (packet.tenant_handout_markdown) {
    panel.append(node("h4", "", "Tenant handout"), packetText(packet.tenant_handout_markdown));
  }
  if (packet.attorney_brief_markdown) {
    panel.append(node("h4", "", "Attorney brief"), packetText(packet.attorney_brief_markdown));
  }
  panel.append(node("footer", "record-meta packet-disclaimer", packet.disclaimer || "For legal-aid triage and attorney review. This packet does not provide formal legal advice."));
  return panel;
}

/** @param {string} label @param {string} [url] */
function sourceLink(label, url) {
  if (!url || !URL.canParse(url)) return null;
  const parsed = new URL(url);
  if (parsed.protocol !== "https:" && parsed.protocol !== "http:") return null;
  const link = node("a", "source-link", label);
  link.href = parsed.href;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  return link;
}

/** @param {string} id @param {string} title @param {string[]} metadata @param {string} detail @param {string} badge @param {string} style */
function evidenceCard(id, title, metadata, detail, badge, style) {
  const card = node("article", "evidence-card");
  const heading = node("div", "card-heading");
  heading.append(node("h3", "", title), node("span", "tag " + style, badge));
  const reference = node("p", "record-meta");
  reference.append(node("span", "record-reference", id));
  const context = metadata.filter(Boolean).join(" · ");
  if (context) reference.append(" · " + context);
  card.append(heading, reference, node("p", "record-detail", detail));
  const locate = button("Show on map", "source-link map-focus", () => selectEvidence(id));
  locate.dataset.record = id;
  locate.setAttribute("aria-label", "Show " + id + " on map");
  card.dataset.recordCard = id;
  card.append(locate);
  return card;
}

/** @param {Brief} brief */
function reliefCards(brief) {
  const panel = node("div", "evidence-list");
  const groups = [
    { title: "Open habitability case required", items: brief.relief.filter(program => program.status === "Possible fit" && program.requiresOpenCase === true) },
    { title: "No open habitability case required", items: brief.relief.filter(program => program.status === "Possible fit" && program.requiresOpenCase === false) },
    { title: "Open-case requirement unconfirmed", items: brief.relief.filter(program => program.status === "Possible fit" && program.requiresOpenCase == null) },
    { title: "Ineligible or missing proof", items: brief.relief.filter(program => program.status !== "Possible fit") },
  ];
  for (const group of groups) {
    if (!group.items.length) continue;
    panel.append(node("h3", "section-subtitle", group.title));
    for (const program of group.items) {
      const card = node("article", "evidence-card");
      card.append(node("h4", "", program.title));
      if (program.agency) card.append(node("p", "record-meta", program.agency));
      card.append(node("p", "record-detail", program.condition));
      const link = program.status === "Possible fit" && sourceLink("Open application ↗", program.intakeUrl);
      if (link) card.append(link);
      panel.append(card);
    }
  }
  return panel;
}

function renderEvidence() {
  const brief = turn?.brief;
  if (!brief) return;
  for (const tab of tabs.querySelectorAll("button")) {
    tab.setAttribute("aria-pressed", String(tab.dataset.section === section));
  }
  const list = node("div", "evidence-list");
  let empty = "";
  if (section === "open") {
    for (const record of brief.complaints) {
      list.append(evidenceCard(record.id, record.title, [record.block, record.inspectionStatus ?? ""], record.detail, "Open 311", "positive"));
    }
    empty = brief.silentDistress
      ? "No open 311 records corroborated this block. The tenant’s report still needs review."
      : "No open 311 records in this review.";
  } else if (section === "excluded") {
    for (const record of brief.excluded) {
      list.append(evidenceCard(record.id, record.isPlantedDecoy ? "Rejected decoy" : "Excluded record", [record.block ?? ""], record.reason, "Excluded", "warning"));
    }
    empty = "No excluded records in this review.";
  } else if (section === "relief") {
    list.append(...reliefCards(brief).childNodes);
    empty = "No relief matches in this review.";
  } else {
    for (const rule of brief.statutes ?? []) {
      const card = node("article", "evidence-card");
      card.append(node("h3", "", rule.title), node("p", "record-reference", rule.citation), node("p", "record-detail", rule.rule));
      list.append(card);
    }
    empty = "No statutes in this review.";
  }
  if (!list.childElementCount) {
    list.append(node("p", "empty-evidence", brief.evidenceStatus === "pending" ? "Continue the intake to review evidence." : empty));
  }
  evidenceContent.replaceChildren(list);
  status("evidence-boundary", brief.evidentiaryBoundary ||
    "100-block 311 records corroborate block or building history only. They do not establish conditions inside a tenant’s unit.");
  updateSelectedCard();
}

function updateSelectedCard() {
  for (const card of evidenceContent.querySelectorAll("article")) {
    const active = card.dataset.recordCard === selected;
    card.classList.toggle("is-selected", active);
    card.querySelector("button")?.setAttribute("aria-pressed", String(active));
  }
}

/** @param {string} id @param {boolean} [fromMap] */
function selectEvidence(id, fromMap = false) {
  if (!turn) return;
  selected = id;
  const next = turn.brief.excluded.some(record => record.id === id) ? "excluded" : "open";
  if (!fromMap) map.select(id);
  if (section !== next) {
    section = next;
    renderEvidence();
  } else {
    updateSelectedCard();
  }
  if (fromMap) {
    const match = [...evidenceContent.querySelectorAll("button")].find(element => element.dataset.record === id);
    match?.scrollIntoView({ block: "nearest" });
  }
}

/** @param {string[][]} rows */
function metricList(rows) {
  const list = node("dl", "memory-list");
  for (const [label, value] of rows) {
    const row = node("div", "memory-row");
    row.append(node("dt", "", label), node("dd", "", value));
    list.append(row);
  }
  return list;
}

function renderMemory() {
  const state = byId("session-state");
  if (!turn || !activeIntake) {
    state.replaceChildren(node("p", "record-detail", "Start an intake to see case details and conversation activity."));
    return;
  }
  const brief = turn.brief;
  const reviewed = brief.evidenceStatus === "complete";
  const id = node("code", "session-id", turn.sessionId);
  state.replaceChildren(id, metricList([
    ["Census tract", brief.tractGeoid || "Pending"],
    ["Hearing urgency", urgencyFor(activeIntake.hearingDate, brief.urgencyTier).label],
    ["Open 311", reviewed ? String(brief.complaints.length) : "Pending"],
    ["Rejected decoys", reviewed ? String(brief.excluded.filter(record => record.isPlantedDecoy).length) : "Pending"],
    ["Agent turns", String(turns)],
    ["Printable checklist", brief.packet ? "Ready" : "Not requested"],
  ]));
}

function renderCase() {
  if (!turn || !activeIntake) return;
  const brief = turn.brief;
  byId("case-title").textContent = brief.block;
  setUrgency(byId("case-urgency"), activeIntake.hearingDate, brief.urgencyTier);
  const meta = [brief.borough, hearingLabel(activeIntake.hearingDate), brief.tractGeoid && "Tract " + brief.tractGeoid].filter(Boolean);
  byId("case-meta").textContent = meta.join(" · ");
  byId("case-intake").textContent = [activeIntake.propertyType, activeIntake.description].filter(Boolean).join(" · ");
  suggestions.replaceChildren();
  if (turn.mode !== "clarify") {
    const actions = new Map((turn.suggestions ?? []).map(action => [action.label.toLowerCase(), action]));
    for (const label of ["Generate printable legal checklist", "Why were decoys rejected?", "Run post-output Equity Audit"]) {
      actions.set(label.toLowerCase(), {label, prompt: label});
    }
    for (const { label, prompt } of actions.values()) suggestions.append(promptButton(label, prompt, false));
  }
  renderEvidence();
  renderMemory();
  renderHistory();
  map.update(brief);
}

/** @param {CaseSummary} entry */
function historyEntry(entry) {
  const item = node("li");
  const address = entry.block;
  const timestamp = new Date(entry.updatedAt);
  const label = nycDate.format(timestamp) === nycDate.format(new Date()) ? historyTime.format(timestamp) : historyDate.format(timestamp);
  const open = button("", "history-item", () => void reopen(entry.sessionId));
  const badge = node("span");
  setUrgency(badge, entry.hearingDate);
  open.disabled = pending !== null;
  if (turn?.sessionId === entry.sessionId) open.setAttribute("aria-current", "true");
  open.append(node("strong", "history-address", address), node("span", "history-meta", label), badge);
  item.append(open);
  return item;
}

function renderHistory() {
  historyList.replaceChildren();
  const today = nycDate.format(new Date());
  const todays = saved.filter(entry => nycDate.format(new Date(entry.updatedAt)) === today);
  const older = saved.filter(entry => nycDate.format(new Date(entry.updatedAt)) !== today);
  if (!todays.length) historyList.append(node("li", "history-empty", "No completed intakes today."));
  for (const entry of todays) historyList.append(historyEntry(entry));
  if (older.length) historyList.append(node("li", "history-label", "Earlier sessions"));
  for (const entry of older) historyList.append(historyEntry(entry));
}

async function refreshHistory() {
  const request = ++historyRequest;
  try {
    const cases = await agent.listCases();
    if (request !== historyRequest) return;
    saved = cases;
    status("history-error", "");
    renderHistory();
  } catch {
    if (request === historyRequest) status("history-error", "Couldn’t load saved cases.");
  }
}

/** @param {string} id */
async function reopen(id) {
  if (pending || turn?.sessionId === id) return;
  status("history-error", "");
  setPending("history");
  try {
    showCase(await agent.loadCase(id));
  } catch (error) {
    status("history-error", error instanceof Error ? error.message : "Couldn’t open the saved case.");
    historyList.querySelector("button")?.focus();
  } finally {
    setPending(null);
  }
}

async function reviewCase() {
  if (pending || !intakeForm.reportValidity()) return;
  const intake = {
    block: block.value.trim(),
    hearingDate: hearing.value,
    propertyType: /** @type {Intake["propertyType"]} */ (property.value),
    description: description.value.trim(),
  };
  if (!intake.block || !intake.description) {
    status("intake-error", "Enter a NYC street block and describe the housing conditions.");
    return;
  }
  status("intake-error", "");
  setPending("review");
  try {
    const result = await agent.review(intake);
    showCase({ intake, turn: result, messages: [{ role: "assistant", turn: result }] });
  } catch (error) {
    status("intake-error", error instanceof Error ? error.message : "Couldn’t review the intake.");
  } finally {
    setPending(null);
    void refreshHistory();
  }
}

/** @param {string} text */
async function sendQuestion(text) {
  const prompt = text.trim();
  if (pending || !turn || !activeIntake || !prompt) return;
  const intake = activeIntake;
  const draft = question.value;
  status("chat-error", "");
  const outgoing = appendUserMessage(prompt);
  if (draft.trim() === prompt) question.value = "";
  setPending("follow-up");
  messages.scrollTop = messages.scrollHeight;
  try {
    turn = await agent.followUp(turn, prompt, intake);
    turns++;
    appendTurn(turn);
    renderCase();
  } catch (error) {
    outgoing.remove();
    if (error instanceof CaseNotFoundError) {
      showIntake(intake.hearingDate, intake.description);
      block.value = intake.block;
      property.value = intake.propertyType ?? "Residential";
      status("intake-error", "This case session ended. Review the intake again to continue.");
    } else {
      question.value = draft || prompt;
      status("chat-error", error instanceof Error ? error.message : "Couldn’t send the question.");
    }
  } finally {
    setPending(null);
    (turn ? question : review).focus();
    void refreshHistory();
  }
}

for (const trigger of newButtons) trigger.addEventListener("click", () => {
  if (stageIntake.hidden || block.value || hearing.value || description.value) showIntake();
  byId("intake-title").focus({ preventScroll: true });
  window.scrollTo(0, 0);
});
hearing.addEventListener("input", () => setUrgency(byId("urgency-preview"), hearing.value));
intakeForm.addEventListener("submit", event => {
  event.preventDefault();
  void reviewCase();
});
byId("chat-form").addEventListener("submit", event => {
  event.preventDefault();
  void sendQuestion(question.value);
});
for (const tab of tabs.querySelectorAll("button")) {
  tab.addEventListener("click", () => {
    section = /** @type {EvidenceSection} */ (tab.dataset.section);
    renderEvidence();
  });
}

showIntake();
void refreshHistory();
