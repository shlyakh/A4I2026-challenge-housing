import { adkExamples, examples, mockAgent } from "./agent.js";
import { createAdkAgent } from "./adk.js";
import { liveAgent, listSavedCases, loadSavedCase } from "./api.js";
import { createRecentCases } from "./history.js";
import "./theme.js";

const deployedAdk = document.querySelector('meta[name="housing-agent-mode"][content="adk"]') !== null;
const mode = deployedAdk ? "adk" : new URLSearchParams(window.location.search).get("mode");
const isAdk = mode === "adk";
const useSavedCasesApi = mode === "live";
const isLive = isAdk || useSavedCasesApi;
const agent = isAdk ? createAdkAgent() : (isLive ? liveAgent : mockAgent);
const recentCases = createRecentCases(!isLive);

/** @typedef {import("./agent.js").AgentTurn} AgentTurn */
/** @typedef {import("./agent.js").Intake} Intake */
/** @typedef {import("./agent.js").Brief} Brief */
/** @typedef {import("./agent.js").Citation} Citation */
/** @typedef {import("./history.js").CaseMessage} CaseMessage */
/** @typedef {import("./history.js").CaseSnapshot} CaseSnapshot */
/** @typedef {import("./history.js").CaseSummary} CaseSummary */
/** @typedef {"evidence" | "relief" | "memo"} BriefSection */

/** @param {string} id */
function byId(id) {
  const element = document.getElementById(id);
  if (!element) throw new Error("Missing interface element: " + id);
  return element;
}

const intakeForm = /** @type {HTMLFormElement} */ (byId("intake-form"));
const block = /** @type {HTMLInputElement} */ (byId("block"));
const hearingDate = /** @type {HTMLInputElement} */ (byId("hearing-date"));
const description = /** @type {HTMLTextAreaElement} */ (byId("description"));
const chatForm = /** @type {HTMLFormElement} */ (byId("chat-form"));
const question = /** @type {HTMLInputElement} */ (byId("question"));
const reviewButton = /** @type {HTMLButtonElement} */ (byId("review-intake"));
const intakeToggle = /** @type {HTMLButtonElement} */ (byId("toggle-intake"));
const intakeExcerpt = byId("intake-excerpt");
const sendButton = /** @type {HTMLButtonElement} */ (byId("send-question"));
const newButton = /** @type {HTMLButtonElement} */ (byId("new-intake"));
const historyButton = /** @type {HTMLButtonElement} */ (byId("recent-cases"));
const historyDialog = /** @type {HTMLDialogElement} */ (byId("case-history"));
const historyList = byId("history-list");
const historyNote = byId("history-note");
const messages = byId("messages");
const suggestions = byId("suggestions");
const tabs = byId("brief-sections");
const overview = byId("brief-overview");
const briefContent = byId("brief-content");
const citationStatus = byId("citation-status");

/** @type {AgentTurn | null} */
let turn = null;
/** @type {Intake | null} */
let reviewedIntake = null;
/** @type {CaseMessage[]} */
let transcript = [];
let historyView = 0;
let intakeExpanded = true;
/** @type {BriefSection} */
let activeSection = "evidence";
/** @type {"review" | "follow-up" | null} */
let pending = null;

/**
 * @template {keyof HTMLElementTagNameMap} Tag
 * @param {Tag} tag
 * @param {string} [className]
 * @param {string} [content]
 * @returns {HTMLElementTagNameMap[Tag]}
 */
function node(tag, className, content) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (content) element.textContent = content;
  return element;
}

/** @param {string} label @param {string | undefined} url */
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

/** @param {string} date */
function dateLabel(date) {
  const parsed = new Date(date + "T00:00:00");
  return Number.isNaN(parsed.getTime())
    ? ""
    : new Intl.DateTimeFormat("en-US", { weekday: "short", month: "short", day: "numeric" }).format(parsed);
}

/** @param {"assistant" | "user"} role */
function messageFrame(role) {
  const message = node("div", "message " + role);
  message.append(node("strong", "message-label", role === "user" ? "You" : "Housing Navigator"));
  return message;
}

/** @param {HTMLElement} message */
function appendMessage(message) {
  messages.append(message);
  messages.scrollTop = messages.scrollHeight;
}

/** @param {AgentTurn} result */
function addAgentMessage(result) {
  const message = messageFrame("assistant");
  const parts = result.replyParts?.length ? result.replyParts : [{ text: result.reply, citations: [] }];
  for (const part of parts) {
    const claim = node("p", "claim", part.text);
    for (const citation of part.citations) {
      const link = node("button", "citation", citation.label);
      link.type = "button";
      link.setAttribute("aria-label", "Show source: " + citation.label);
      link.addEventListener("click", () => openCitation(citation, result.brief));
      claim.append(" ", link);
    }
    message.append(claim);
  }
  appendMessage(message);
}

/** @param {CaseMessage} entry */
function showMessage(entry) {
  if (entry.role === "assistant") {
    addAgentMessage(entry.turn);
  } else {
    const message = messageFrame("user");
    message.append(node("p", "", entry.text));
    appendMessage(message);
  }
}

/** @param {CaseMessage} entry */
function recordMessage(entry) {
  transcript.push(entry);
  showMessage(entry);
}

function saveActiveCase() {
  if (!reviewedIntake || !turn) return;
  recentCases.save({
    intake: reviewedIntake,
    turn,
    messages: [...transcript],
    updatedAt: new Date().toISOString(),
  });
}

/** @param {string} id @param {string} text */
function setError(id, text) {
  const error = byId(id);
  error.textContent = text;
  error.hidden = !text;
}

function updateControls() {
  newButton.disabled = pending !== null;
  historyButton.disabled = pending !== null;
  reviewButton.disabled = pending !== null;
  reviewButton.textContent = pending === "review" ? "Reviewing…" : "Review case";
  intakeForm.hidden = !intakeExpanded;
  reviewButton.hidden = !intakeExpanded;
  byId("intake-actions").hidden = !intakeExpanded && isLive;
  intakeToggle.hidden = !turn;
  intakeToggle.disabled = pending !== null;
  intakeToggle.setAttribute("aria-expanded", String(intakeExpanded));
  intakeToggle.textContent = intakeExpanded ? "Hide intake" : "View intake";
  intakeExcerpt.hidden = intakeExpanded || !reviewedIntake;
  intakeExcerpt.textContent = reviewedIntake?.description ?? "";
  for (const input of [block, hearingDate, description]) input.disabled = pending !== null;
  for (const button of document.querySelectorAll("#examples button")) {
    /** @type {HTMLButtonElement} */ (button).disabled = pending !== null;
  }
  question.disabled = !turn || pending !== null;
  question.placeholder = turn ? "Ask about this case…" : "Review a case to ask a question";
  sendButton.disabled = question.disabled;
  sendButton.textContent = pending === "follow-up" ? "Sending…" : "Send";

  const defaultPrompts = turn?.brief.excluded.length
    ? ["Why were records excluded?", "What proof is missing?", "Which relief options might fit?"]
    : ["What evidence should I collect?", "Which relief options might fit?"];
  suggestions.replaceChildren();
  if (turn) {
    const prompts = turn.suggestions ?? defaultPrompts.map((label) => ({ label, prompt: label }));
    for (const { label, prompt } of prompts) {
      const button = node("button", "suggestion", label);
      button.type = "button";
      button.disabled = pending !== null;
      button.addEventListener("click", () => void sendQuestion(prompt));
      suggestions.append(button);
    }
  }
}

/** @param {Brief} brief */
function renderEvidence(brief) {
  const section = node("section", "brief-section");
  if (brief.evidenceStatus === "pending") {
    section.append(node("h3", "", "Evidence review pending"), node("p", "record-detail", "Continue the conversation to review city records."));
    return section;
  }
  section.append(node("h3", "", "Open residential complaints"));
  if (brief.complaints.length) {
    const evidence = node("div", "evidence-grid grid");
    for (const complaint of brief.complaints) {
      const card = node("article", "evidence-card min-w-0");
      card.id = citationKey("complaint", complaint.id);
      const cardTitle = node("div", "card-heading");
      cardTitle.append(node("h4", "", complaint.title), node("span", "tag positive", "Open"));
      const reference = node("p", "record-meta");
      reference.append(
        node("span", "record-reference", complaint.id),
        " · " + [complaint.block, complaint.inspectionStatus].filter(Boolean).join(" · "),
      );
      card.append(
        cardTitle,
        reference,
        node("p", "record-detail", complaint.detail),
      );
      const source = sourceLink("View source", complaint.sourceUrl);
      if (source) card.append(source);
      evidence.append(card);
    }
    section.append(evidence);
  } else {
    const empty = node("div", "empty-evidence");
    empty.append(node("strong", "", isLive ? "No open 311 match found" : "No open match in this demo"), node("p", "", "The tenant’s report still needs review. Use the next steps to gather additional evidence."));
    section.append(empty);
  }
  if (brief.excluded.length) {
    const excluded = node("details", "excluded");
    const records = node("ul", "excluded-list");
    for (const record of brief.excluded) {
      const item = node("li", "", record.id + (record.isPlantedDecoy ? " · Planted case" : "") + " · " + record.reason);
      item.id = citationKey("excluded", record.id);
      records.append(item);
    }
    const caption = brief.excluded.length === 1 ? "Why 1 record was excluded" : "Why " + brief.excluded.length + " records were excluded";
    excluded.append(node("summary", "", caption), records);
    section.append(excluded);
  }
  if (brief.evidentiaryBoundary) section.append(node("p", "record-detail", brief.evidentiaryBoundary));
  return section;
}

/** @param {Brief} brief */
function renderRelief(brief) {
  const section = node("section", "brief-section");
  if (brief.evidenceStatus === "pending" && !brief.relief.length && !brief.statutes?.length) {
    section.append(node("h3", "", "Relief review pending"), node("p", "record-detail", "Continue the intake to review relief programs and housing rules."));
    return section;
  }
  section.append(node("h3", "", "Potential relief"));
  for (const program of brief.relief) {
    const card = node("article", "evidence-card");
    if (program.id) card.id = citationKey("program", program.id);
    const cardTitle = node("div", "card-heading");
    cardTitle.append(node("h4", "", program.title), node("span", "tag " + (program.status === "Possible fit" ? "positive" : "warning"), program.status));
    card.append(cardTitle);
    if (program.agency) card.append(node("p", "record-meta", program.agency));
    if (program.requiresOpenCase) card.append(node("p", "record-meta", "Open habitability case required"));
    card.append(node("p", "record-detail", program.condition));
    const links = node("div", "source-links");
    const eligibility = sourceLink("Eligibility rules", program.sourceUrl);
    const application = sourceLink("Apply", program.intakeUrl);
    if (eligibility) links.append(eligibility);
    if (application) links.append(application);
    if (links.childElementCount) card.append(links);
    section.append(card);
  }
  if (brief.statutes?.length) {
    section.append(node("h3", "section-subtitle", "Housing rules"));
    for (const rule of brief.statutes) {
      const card = node("article", "rule-source");
      card.id = citationKey("statute", rule.citation);
      card.append(node("h4", "", rule.title), node("p", "record-meta", rule.citation), node("p", "record-detail", rule.rule));
      section.append(card);
    }
    return section;
  }
  if (!brief.housingRule) return section;
  const rule = node("article", "rule-source");
  rule.id = citationKey("statute", brief.housingRuleCitation);
  rule.append(node("h3", "", "Housing rule"));
  if (brief.housingRuleCitation) rule.append(node("p", "record-meta", brief.housingRuleCitation));
  rule.append(node("p", "record-detail", brief.housingRule));
  const ruleSource = sourceLink("View official text", brief.housingRuleUrl);
  if (ruleSource) rule.append(ruleSource);
  section.append(rule);
  return section;
}

/** @param {Brief} brief */
function renderMemo(brief) {
  const section = node("section", "brief-section");
  const nextSteps = node("ol", "next-steps");
  for (const step of brief.nextSteps) nextSteps.append(node("li", "", step));
  section.append(
    node("h3", "", "Draft for attorney review"),
    node("p", "draft-memo", brief.memo || "Request a printable packet in the conversation to draft the attorney memo."),
  );
  if (brief.checklist?.length) {
    const checklist = node("ul", "checklist");
    for (const item of brief.checklist) {
      const step = node("li");
      step.append(node("p", "", item.step), node("p", "record-meta", item.owner + " · " + item.deadline));
      checklist.append(step);
    }
    section.append(node("h3", "section-subtitle", "Tenant action checklist"), checklist);
  }
  if (brief.tenantHandout) {
    const handout = node("details", "excluded");
    handout.append(node("summary", "", "Tenant handout"), node("p", "draft-memo", brief.tenantHandout));
    section.append(handout);
  }
  if (brief.tractContext) {
    const tract = node("article", "rule-source");
    tract.id = citationKey("tract", brief.tractGeoid);
    tract.append(node("h3", "", "Tract context"), node("p", "record-detail", brief.tractContext));
    const sources = node("div", "source-links");
    for (const source of brief.tractSources ?? []) {
      sources.append(sourceLink(source.label, source.url) ?? node("span", "record-meta", source.label));
    }
    if (sources.childElementCount) tract.append(sources);
    section.append(tract);
  }
  if (brief.nextSteps.length) section.append(node("h3", "section-subtitle", "Evidence checklist"), nextSteps);
  return section;
}

const sectionRenderers = { evidence: renderEvidence, relief: renderRelief, memo: renderMemo };

/** @type {Record<Citation["kind"], BriefSection>} */
const citationSections = { complaint: "evidence", excluded: "evidence", program: "relief", statute: "relief", tract: "memo" };

/** @param {Citation["kind"]} kind @param {string} [id] */
function citationKey(kind, id = "") {
  return "source-" + kind + "-" + id;
}

/** @param {Citation} citation @param {Brief} citedBrief */
function openCitation(citation, citedBrief) {
  if (!Object.hasOwn(citationSections, citation.kind)) return;
  const section = citationSections[citation.kind];
  citationStatus.hidden = true;
  citationStatus.replaceChildren();
  activeSection = section;
  renderBrief();
  const key = citationKey(citation.kind, citation.id);
  /** @type {Element | null} */
  let target = document.getElementById(key);
  if (!target) {
    const earlier = sectionRenderers[section](citedBrief);
    target = [...earlier.querySelectorAll("[id]")].find((item) => item.id === key) ?? null;
    citationStatus.append(node("p", "", "Reference from an earlier reply: " + citation.label + "."));
    citationStatus.hidden = false;
    if (!target) {
      citationStatus.scrollIntoView({ block: "nearest" });
      return;
    }
    if (target instanceof HTMLLIElement) {
      const list = node("ul", "excluded-list");
      list.append(target);
      citationStatus.append(list);
    } else {
      citationStatus.append(target);
    }
  }
  target.closest("details")?.setAttribute("open", "");
  target.setAttribute("tabindex", "-1");
  if (target instanceof HTMLElement) target.focus({ preventScroll: true });
  target.scrollIntoView({ block: "nearest" });
}

function renderBrief() {
  const brief = turn?.brief;
  tabs.hidden = !brief;
  overview.hidden = !brief;
  const status = byId("brief-status");
  status.hidden = !brief;
  const hearing = brief ? dateLabel(brief.hearingDate) : "";
  const hearingTag = byId("brief-hearing");
  hearingTag.hidden = !hearing;
  hearingTag.textContent = hearing ? "Hearing " + hearing : "";
  const urgencyTag = byId("brief-urgency");
  urgencyTag.hidden = !brief?.urgency;
  urgencyTag.textContent = brief?.urgency ?? "";
  byId("metro").textContent = brief?.metro ?? (isLive ? "Intake workspace" : "San Francisco, CA");
  byId("workspace-title").textContent = brief?.block ?? "New housing intake";
  if (!brief) {
    citationStatus.hidden = true;
    const empty = node("div", "brief-empty");
    empty.append(
      node("div", "empty-icon", "▤"),
      node("h3", "", pending === "review" ? "Preparing the brief…" : "Start with a tenant intake"),
      node("p", "", "The brief will show 311 evidence, possible relief, and what to collect next."),
    );
    briefContent.replaceChildren(empty);
    return;
  }
  const evidenceCount = byId("evidence-count");
  const reliefCount = byId("relief-count");
  evidenceCount.hidden = reliefCount.hidden = brief.evidenceStatus === "pending";
  evidenceCount.textContent = String(brief.complaints.length);
  reliefCount.textContent = String(brief.relief.length);
  const summary = node("div", "brief-summary grid");
  const narrative = node("div", "case-summary");
  narrative.append(node("h3", "", "Case summary"), node("p", "", brief.summary));
  summary.append(narrative);
  const nextStep = brief.nextSteps[0];
  if (nextStep) {
    const action = node("div", "next-action");
    action.append(node("h3", "", "What to collect next"), node("p", "", nextStep));
    summary.append(action);
  }
  const wasOpen = overview.querySelector("details")?.open ?? false;
  overview.replaceChildren(summary);
  if (turn?.activity?.length) {
    const activity = node("details", "activity");
    activity.open = wasOpen;
    activity.append(node("summary", "", "What the agent checked" + (isLive ? "" : " · Sample")));
    const steps = node("ul", "activity-list");
    for (const step of turn.activity) {
      const item = node("li");
      item.append(node("strong", "", step.label), node("p", "", step.detail));
      steps.append(item);
    }
    activity.append(steps);
    overview.append(activity);
  }
  for (const tab of tabs.querySelectorAll("button")) {
    tab.setAttribute("aria-pressed", String(tab.dataset.section === activeSection));
  }
  briefContent.replaceChildren(sectionRenderers[activeSection](brief));
}

function clearCase() {
  turn = null;
  reviewedIntake = null;
  transcript = [];
  intakeExpanded = true;
  activeSection = "evidence";
  overview.replaceChildren();
  messages.replaceChildren(node("p", "chat-empty", "Review a case to start the conversation."));
  question.value = "";
  setError("intake-error", "");
  setError("chat-error", "");
  updateControls();
  renderBrief();
}

async function reviewCase(focusBrief = false) {
  if (pending || !intakeForm.reportValidity()) return;
  const intake = { block: block.value.trim(), hearingDate: hearingDate.value, description: description.value.trim() };
  if (!intake.block || !intake.description) {
    setError("intake-error", "Enter a street block and describe what happened.");
    return;
  }
  clearCase();
  pending = "review";
  updateControls();
  renderBrief();
  try {
    turn = await agent.review(intake);
    reviewedIntake = intake;
    intakeExpanded = false;
    messages.replaceChildren();
    recordMessage({ role: "assistant", turn });
    saveActiveCase();
  } catch (error) {
    setError("intake-error", error instanceof Error ? error.message : "Couldn’t review the intake. Try again.");
  } finally {
    pending = null;
    updateControls();
    renderBrief();
    if (turn && focusBrief) byId("brief-title").focus();
  }
}

/** @param {string} text */
async function sendQuestion(text) {
  const prompt = text.trim();
  if (!turn || !prompt || pending) return;
  pending = "follow-up";
  setError("chat-error", "");
  updateControls();
  try {
    const result = await agent.followUp(turn, prompt);
    turn = { ...result, activity: result.activity ?? turn.activity };
    recordMessage({ role: "user", text: prompt });
    recordMessage({ role: "assistant", turn });
    saveActiveCase();
    question.value = "";
    renderBrief();
  } catch (error) {
    setError("chat-error", error instanceof Error ? error.message : "Couldn’t send the question. Try again.");
  } finally {
    pending = null;
    updateControls();
    question.focus();
  }
}

/** @param {Intake} intake */
function fillIntake(intake) {
  block.value = intake.block;
  hearingDate.value = intake.hearingDate;
  description.value = intake.description;
}

/** @param {CaseSnapshot} snapshot */
function restoreCase(snapshot) {
  clearCase();
  reviewedIntake = snapshot.intake;
  fillIntake(snapshot.intake);
  turn = snapshot.turn;
  intakeExpanded = false;
  transcript = [...snapshot.messages];
  messages.replaceChildren();
  for (const entry of transcript) showMessage(entry);
  updateControls();
  renderBrief();
}

/** @param {CaseSummary[]} [saved] */
function renderHistory(saved = []) {
  const cases = new Map(saved.map((item) => [item.sessionId, item]));
  for (const item of recentCases.list()) {
    const savedItem = cases.get(item.sessionId);
    if (!savedItem || item.updatedAt >= savedItem.updatedAt) cases.set(item.sessionId, item);
  }
  const sorted = [...cases.values()].sort((first, second) => second.updatedAt.localeCompare(first.updatedAt));
  historyList.replaceChildren();
  if (!sorted.length) {
    historyList.append(node("li", "history-empty", "Review an intake to add your first case."));
  }
  for (const item of sorted) {
    const row = node("li");
    const button = node("button", "history-item");
    button.type = "button";
    button.append(node("strong", "", item.block));
    const hearing = dateLabel(item.hearingDate);
    const current = item.sessionId === turn?.sessionId;
    const updated = new Date(item.updatedAt);
    const updatedLabel = Number.isNaN(updated.getTime()) ? "" : new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }).format(updated);
    const details = [current ? "Current case" : "", hearing ? "Hearing " + hearing : "", updatedLabel ? "Updated " + updatedLabel : ""].filter(Boolean);
    if (details.length) button.append(node("span", "", details.join(" · ")));
    button.addEventListener("click", () => void selectCase(item));
    row.append(button);
    historyList.append(row);
  }
}

/** @param {CaseSummary} item */
async function selectCase(item) {
  setError("history-error", "");
  const view = ++historyView;
  try {
    let snapshot = recentCases.find(item.sessionId);
    if (useSavedCasesApi && (!snapshot || snapshot.updatedAt < item.updatedAt)) {
      historyNote.textContent = "Opening the saved case…";
      snapshot = await loadSavedCase(item.sessionId);
      if (!historyDialog.open || view !== historyView) return;
      recentCases.save(snapshot);
    }
    if (!snapshot) throw new Error("This case is no longer available.");
    restoreCase(snapshot);
    historyDialog.close();
    historyButton.focus();
  } catch (error) {
    if (!historyDialog.open || view !== historyView) return;
    historyNote.textContent = "Select a case to reopen its intake, conversation, and brief.";
    setError("history-error", error instanceof Error ? error.message : "Couldn’t reopen this case.");
  }
}

async function openHistory() {
  const view = ++historyView;
  setError("history-error", "");
  renderHistory();
  historyNote.textContent = useSavedCasesApi ? "Looking for saved cases…" : isAdk ? "Showing cases reviewed in this tab." : "Sample cases stay in this browser tab.";
  historyDialog.showModal();
  if (!useSavedCasesApi) return;
  try {
    const saved = await listSavedCases();
    if (!historyDialog.open || view !== historyView) return;
    historyNote.textContent = saved
      ? "Select a case to reopen its intake, conversation, and brief."
      : "Showing cases reviewed in this tab. The service has no saved case history yet.";
    renderHistory(saved ?? []);
  } catch (error) {
    if (!historyDialog.open || view !== historyView) return;
    historyNote.textContent = "Showing cases reviewed in this tab.";
    setError("history-error", error instanceof Error ? error.message : "Couldn’t load saved cases.");
  }
}

intakeForm.addEventListener("submit", (event) => {
  event.preventDefault();
  void reviewCase(true);
});
intakeForm.addEventListener("input", () => {
  if (turn) clearCase();
  else setError("intake-error", "");
});
intakeToggle.addEventListener("click", () => {
  intakeExpanded = !intakeExpanded;
  updateControls();
  if (intakeExpanded) block.focus();
});
chatForm.addEventListener("submit", (event) => {
  event.preventDefault();
  void sendQuestion(question.value);
});
newButton.addEventListener("click", () => {
  intakeForm.reset();
  clearCase();
  block.focus();
});
historyButton.addEventListener("click", () => void openHistory());
for (const tab of tabs.querySelectorAll("button")) {
  tab.addEventListener("click", () => {
    const section = tab.dataset.section;
    if (section === "evidence" || section === "relief" || section === "memo") {
      activeSection = section;
      citationStatus.hidden = true;
      renderBrief();
    }
  });
}
for (const example of isAdk ? adkExamples : (isLive ? [] : examples)) {
  const button = node("button", "example-option", example.label);
  button.type = "button";
  button.addEventListener("click", () => {
    byId("example-picker").removeAttribute("open");
    fillIntake(example.intake);
    if (isAdk) {
      clearCase();
      block.focus();
    } else {
      void reviewCase(true);
    }
  });
  byId("examples").append(button);
}
byId("example-picker").hidden = useSavedCasesApi;

if (isLive) {
  byId("workspace-mode").textContent = isAdk && !deployedAdk ? "ADK preview" : "Live agent";
  byId("brief-status").textContent = "Draft for review";
  clearCase();
} else {
  const saved = recentCases.latest();
  if (saved) {
    restoreCase(saved);
  } else {
    fillIntake(examples[0].intake);
    void reviewCase();
  }
}
byId("workspace-startup").hidden = true;
