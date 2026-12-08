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
 */

export {};
