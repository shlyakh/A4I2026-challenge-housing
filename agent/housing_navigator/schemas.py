"""Vertex-AI-compatible Pydantic response schemas for the Frontend UI contract.

All nested models use concrete typed fields (no untyped dict[str, Any]) so
Vertex AI structured output (`output_schema`) validates cleanly on every turn.
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class ClarifyingQuestion(BaseModel):
    """A single concise intake question when critical context is missing."""

    id: str = Field(description="Short snake_case identifier, e.g. 'hearing_date'.")
    question: str = Field(
        description="Plain-English question the paralegal can ask the tenant directly."
    )
    quick_replies: list[str] = Field(
        default_factory=list,
        description="2-4 clickable UI quick-reply chip labels.",
    )


class CorroboratedComplaint(BaseModel):
    """An eligible open residential 100-block 311 habitability record."""

    request_id: str = Field(description="Municipal 311 request_id.")
    block_address: str = Field(description="100-block redacted street address.")
    census_tract_geoid: str = Field(
        description="11-character zero-padded census tract GEOID string."
    )
    raw_complaint_type: str = Field(description="Municipal complaint category.")
    inspection_status: str = Field(description="Current open inspection status.")
    cosine_similarity: Optional[float] = Field(
        default=None,
        description="Cosine similarity score (0.0 to 1.0) from BigQuery VECTOR_SEARCH.",
    )
    narrative_excerpt: str = Field(
        description="Concise 1-sentence plain-English summary of the 311 narrative."
    )


class ExcludedCandidate(BaseModel):
    """A high-similarity 311 candidate rejected by relational eligibility rules."""

    request_id: str = Field(description="Municipal 311 request_id (including DECOY-*).")
    block_address: str = Field(description="100-block address of the excluded record.")
    is_planted_decoy: bool = Field(
        description="True if request_id starts with 'DECOY-'."
    )
    exclusion_reason: str = Field(
        description="Exact reason excluded (e.g., Commercial property, Closed - Abated, Closed - No Violation)."
    )


class ReliefProgramMatch(BaseModel):
    """An eligible emergency rental stabilization program."""

    program_name: str = Field(description="Official relief program name.")
    administering_agency: str = Field(description="Agency administering the fund.")
    requires_open_habitability_case: bool = Field(
        description="True if this fund requires an open residential habitability case."
    )
    eligibility_status: str = Field(
        default="Potential match",
        description="Deterministic Track 2 status: 'Potential match', 'Needs more information', or 'Does not match'.",
    )
    fit_summary: str = Field(
        description="One active-voice sentence explaining why this household qualifies today."
    )
    missing_information: list[str] = Field(
        default_factory=list,
        description="Any remaining household/income/document facts needed to confirm full eligibility.",
    )
    intake_url: str = Field(description="Application or referral URL from the bulletin.")


class IneligibleReliefProgram(BaseModel):
    """A local relief program the household does not currently qualify for or needs more info for."""

    program_name: str = Field(description="Official relief program name.")
    eligibility_status: str = Field(
        default="Does not match",
        description="Deterministic Track 2 status: 'Does not match' or 'Needs more information'.",
    )
    reason: str = Field(
        description="Why ineligible or incomplete today and what proof (e.g., open 311 case) would unlock it."
    )
    missing_information: list[str] = Field(
        default_factory=list,
        description="Missing household or habitability evidence items.",
    )
    intake_url: str = Field(
        default="",
        description="Application or referral URL from the bulletin, if applicable.",
    )


class StatuteMatch(BaseModel):
    """An applicable state or municipal housing ordinance citation."""

    code_citation: str = Field(description="Exact statutory code citation.")
    ordinance_title: str = Field(description="Statute or ordinance title.")
    plain_english_rule: str = Field(
        description="One short, active-voice sentence explaining what the rule requires or protects."
    )


class TractContext(BaseModel):
    """Fan-out-safe neighborhood context (no audit_* demographic columns)."""

    census_tract_geoid: str = Field(
        description="11-character zero-padded census tract GEOID string."
    )
    county_name: str = Field(default="", description="County or borough name.")
    severe_rent_burden_pct: Optional[float] = Field(
        default=None,
        description="Real ACS share (%) of renter households paying 50%+ of income on rent.",
    )
    median_gross_rent_usd: Optional[float] = Field(
        default=None, description="Real ACS median monthly gross rent in USD."
    )
    annual_filings_modeled: Optional[int] = Field(
        default=None,
        description="Pre-aggregated 4-quarter [Modeled] annual eviction filings in this tract.",
    )
    open_residential_311_count: Optional[int] = Field(
        default=None,
        description="Count of real open residential 311 complaints in this tract.",
    )
    metro_comparison: str = Field(
        default="",
        description="One concise sentence comparing this tract against the metro baseline.",
    )
    byod_open_hpd_buildings: Optional[int] = Field(
        default=None,
        description="Count of buildings with open HPD violations in this tract from BYOD data, if available.",
    )
    byod_open_hpd_class_c: Optional[int] = Field(
        default=None,
        description="Sum of open Class C HPD violations in this tract from BYOD data, if available.",
    )
    byod_conh_buildings: Optional[int] = Field(
        default=None,
        description="Count of CONH pilot buildings in this tract from BYOD data, if available.",
    )
    byod_avg_unitsres: Optional[float] = Field(
        default=None,
        description="Average residential units per multifamily lot in this tract from BYOD PLUTO, if available.",
    )
    provenance_badge: str = Field(
        default="ACS & 311: Real Public Data | Eviction Filings: [Modeled]",
        description="Explicit real vs. modeled data provenance badge for the UI.",
    )


class TriageDetails(BaseModel):
    """Expandable structured evidence cards backing the paralegal summary."""

    has_open_habitability_evidence: Optional[bool] = Field(
        default=None,
        description="True if at least one eligible open residential 311 case corroborated the crisis.",
    )
    silent_distress_alert: bool = Field(
        default=False,
        description="True when zero open residential 311 records exist on/near the block.",
    )
    corroborated_311: list[CorroboratedComplaint] = Field(
        default_factory=list,
        description="Eligible open residential 100-block 311 matches.",
    )
    excluded_decoys: list[ExcludedCandidate] = Field(
        default_factory=list,
        description="Near-miss 311 records rejected as Commercial, Closed, or DECOY-*.",
    )
    eligible_relief_programs: list[ReliefProgramMatch] = Field(
        default_factory=list,
        description="Relief programs the household can apply for today.",
    )
    ineligible_relief_programs: list[IneligibleReliefProgram] = Field(
        default_factory=list,
        description="Relief programs currently blocked and how to unlock them.",
    )
    statutes: list[StatuteMatch] = Field(
        default_factory=list,
        description="Applicable municipal/state housing statutes.",
    )
    tract_context: Optional[TractContext] = Field(
        default=None,
        description="Fan-out-safe neighborhood rent burden and [Modeled] eviction context.",
    )
    missing_evidence_guidance: Optional[str] = Field(
        default=None,
        description="Alternative documentation, 311 inspection guidance, and non-habitability relief options when open 311 proof is missing.",
    )
    personalized_action_plan: list[str] = Field(
        default_factory=list,
        description="Practical, prioritized next steps (documents, applications, deadlines, legal-aid follow-up).",
    )
    evidentiary_boundary: str = Field(
        default=(
            "100-block 311 records corroborate block/building history only, not an "
            "individual apartment lease or unit inspection; eviction counts are [Modeled] baselines."
        ),
        description="Mandatory evidentiary caveat displayed on the UI card.",
    )


class ChecklistItem(BaseModel):
    """A single printable action item written in clear, active legal style."""

    step: str = Field(
        description="Short active-voice action starting with a strong verb (e.g., 'Photograph the cold radiator with a thermometer today')."
    )
    deadline: str = Field(
        description="Concrete timing (e.g., 'Today', 'Before Monday 9:00 AM hearing', 'Within 48 hours')."
    )
    owner: Literal["Tenant", "Paralegal", "Attorney"] = Field(
        description="Who performs this step."
    )


class PrintableLegalDocument(BaseModel):
    """Print-ready Tenant Handout Checklist + Attorney Brief (Columbia Law style)."""

    title: str = Field(
        description="Clean print header title, e.g., 'Tenant Action Checklist & Legal-Aid Intake Brief'."
    )
    writing_standard: str = Field(
        default="Columbia Law School Writing Center — Clear and Active Legal Writing",
        description="Legal writing standard applied to this printable packet.",
    )
    tenant_checklist_items: list[ChecklistItem] = Field(
        default_factory=list,
        description="Ordered printable checkbox items the paralegal can hand to the tenant.",
    )
    tenant_handout_markdown: str = Field(
        description="Print-ready Markdown handout for the tenant in plain, active English with checkboxes."
    )
    attorney_brief_markdown: str = Field(
        description="Concise, active-voice legal-aid intake memo for the supervising attorney citing verified IDs, statutes, and boundaries."
    )
    disclaimer: str = Field(
        default=(
            "Prepared for internal legal-aid triage and tenant preparation. "
            "This handout is not formal legal advice; a supervising attorney reviews every case."
        ),
        description="Print footer disclaimer.",
    )


class EquityAuditCohort(BaseModel):
    """Post-output Equity Audit metrics for one cohort (selected, baseline, or silent distress)."""

    cohort: str = Field(
        description="Cohort name: 'selected_tracts', 'metro_baseline', or 'silent_distress_unselected'."
    )
    tract_count: int = Field(description="Number of census tracts in this cohort.")
    avg_severe_rent_burden_pct: Optional[float] = None
    avg_no_vehicle_pct: Optional[float] = None
    avg_audit_black_pct: Optional[float] = None
    avg_audit_hispanic_pct: Optional[float] = None
    avg_audit_asian_pct: Optional[float] = None
    avg_audit_indigenous_pct: Optional[float] = None
    avg_audit_white_pct: Optional[float] = None
    avg_open_res_311: Optional[float] = None
    avg_annual_filings_modeled: Optional[float] = None


class EquityAuditSummary(BaseModel):
    """Strictly post-output fairness review comparing selected tracts vs. metro baseline."""

    audited_tract_geoids: list[str] = Field(default_factory=list)
    cohorts: list[EquityAuditCohort] = Field(default_factory=list)
    key_finding: str = Field(
        description="Plain-English takeaway on whether open-311 filtering under-serves silent-distress tracts."
    )
    outreach_recommendation: str = Field(
        description="Non-demographic outreach adaptation (e.g., mobile intake clinics)."
    )


class NavigatorResponse(BaseModel):
    """Top-level Frontend UI JSON envelope returned on every ADK turn."""

    mode: Literal[
        "clarify",
        "triage_summary",
        "printable_legal_packet",
        "equity_audit",
    ] = Field(
        description=(
            "'clarify' when asking 1-3 short missing-context questions; "
            "'triage_summary' for concise paralegal summary + expandable details; "
            "'printable_legal_packet' when delivering the Columbia Law print checklist & attorney brief; "
            "'equity_audit' when delivering a post-output Equity Audit."
        )
    )
    metro_area: str = Field(description="Active metro area (e.g., New York).")
    urgency_tier: Literal["CRITICAL_72H", "HIGH_14D", "STANDARD", "UNKNOWN"] = Field(
        default="UNKNOWN",
        description="Court hearing urgency tier based on days until hearing.",
    )
    summary_for_paralegal: str = Field(
        description=(
            "Short, plain-English, active-voice summary (2-4 crisp sentences or short bullets) "
            "that the paralegal can immediately read and explain to the tenant."
        )
    )
    clarifying_questions: list[ClarifyingQuestion] = Field(
        default_factory=list,
        description="Populated ONLY when mode='clarify' (at most 3 short questions).",
    )
    details: Optional[TriageDetails] = Field(
        default=None,
        description="Structured evidence cards backing the summary (expandable in the UI).",
    )
    printable_document: Optional[PrintableLegalDocument] = Field(
        default=None,
        description="Populated ONLY when mode='printable_legal_packet'.",
    )
    equity_audit: Optional[EquityAuditSummary] = Field(
        default=None,
        description="Populated ONLY when mode='equity_audit'.",
    )
    suggested_next_actions: list[str] = Field(
        default_factory=list,
        description="2-4 short UI action button labels (e.g., 'Generate printable legal checklist').",
    )
