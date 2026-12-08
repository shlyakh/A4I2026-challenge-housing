/**
 * @typedef {{ block: string, hearingDate: string, description: string, propertyType?: "Residential" | "Commercial" }} Intake
 * @typedef {{ id: string, title: string, block: string, detail: string, inspectionStatus?: string, violationClass?: string }} Complaint
 * @typedef {{ title: string, condition: string, status: 'Possible fit' | 'Does not fit', agency?: string, requiresOpenCase?: boolean, intakeUrl?: string }} ReliefOption
 * @typedef {{ label: string, failed: boolean }} ActivityStep
 * @typedef {{ step: string, deadline: string, owner: string }} ChecklistItem
 * @typedef {{ title: string, writing_standard?: string, tenant_checklist_items: ChecklistItem[], tenant_handout_markdown: string, attorney_brief_markdown: string, disclaimer?: string }} LegalPacket
 * @typedef {{ cohort: string, tract_count: number, avg_severe_rent_burden_pct?: number, avg_open_res_311?: number, avg_annual_filings_modeled?: number }} AuditCohort
 * @typedef {{ cohorts: AuditCohort[], key_finding: string, outreach_recommendation: string }} EquityAudit
 * @typedef {"clarify" | "triage_summary" | "printable_legal_packet" | "equity_audit"} TurnMode
 * @typedef {{
 *   block: string,
 *   evidenceStatus?: "pending" | "complete",
 *   urgencyTier?: string,
 *   silentDistress?: boolean,
 *   complaints: Complaint[],
 *   excluded: { id: string, reason: string, block?: string, isPlantedDecoy?: boolean }[],
 *   relief: ReliefOption[],
 *   statutes?: { citation: string, title: string, rule: string }[],
 *   tractGeoid?: string,
 *   borough?: string,
 *   tractMetrics?: { burdenPct?: number, medianRent?: number, modeledFilings?: number, openCount?: number },
 *   evidentiaryBoundary?: string,
 *   tenantHandout?: string,
 *   checklist?: ChecklistItem[],
 *   packet?: LegalPacket
 * }} Brief
 * @typedef {{ sessionId: string, mode: TurnMode, reply: string, brief: Brief, packet?: LegalPacket, equityAudit?: EquityAudit, questions?: {question: string, quickReplies: string[]}[], activity?: ActivityStep[], suggestions?: { label: string, prompt: string }[] }} AgentTurn
 */

export {};
