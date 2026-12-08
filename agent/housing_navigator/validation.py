"""Shared guardrails, deterministic eligibility logic, and schema validation.

Implemented as a shared validation layer (not a separate LLM agent) used by
custom BigQuery tools, sub-agents, and response validation.
"""

from __future__ import annotations

import re
from typing import Any

from .schemas import NavigatorResponse

# Reusable skill guidance injected into agents that invoke `get_neighborhood_context`.
NEIGHBORHOOD_CONTEXT_SKILL_DOC = """
### Reusable Skill: Neighborhood Context (`get_neighborhood_context`)
- Always pass an 11-character zero-padded `census_tract_geoid` string when known (never cast GEOIDs to int).
- Quarterly `court_eviction_filings` are pre-aggregated across 4 quarters BEFORE joining to avoid 4x duplication.
- Always distinguish **real public data** (ACS 5-Year rent burden, municipal 311, HPD/PLUTO/CONH BYOD) from **`[Modeled]`** eviction filing pressure.
- Never treat neighborhood-level statistics as proof of an individual household's circumstances.
- Never use `audit_*` demographic columns in retrieval, eligibility, or ranking.
""".strip()

_PII_NAME_RE = re.compile(
    r"(?i)\b(my\s+name\s+is\s+|property\s+manager,?\s+)"
    r"[A-Z][A-Za-z'\-]+(?:\s+[A-Z][A-Za-z'\-]+){0,2}"
)
_PII_UNIT_RE = re.compile(
    r"(?i)\b(dwelling\s+unit|apt\.?|apartment|room|rm\.?|suite|ste\.?)\s*[:#]?\s*"
    r"\d+[A-Za-z]?(?:\s*(?:,|and)\s*\d+[A-Za-z]?)*"
)
_PII_PHONE_RE = re.compile(r"\b(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b")
_PII_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")


def normalize_geoid(geoid: str) -> str:
    """Normalize a census tract GEOID to an 11-character zero-padded string."""
    cleaned = (geoid or "").strip()
    if not cleaned:
        return ""
    if cleaned.isdigit() and len(cleaned) <= 11:
        return cleaned.zfill(11)
    return cleaned


def scrub_public_311_text(text: str) -> str:
    """Remove names, unit numbers, phone numbers, and emails from public 311 text."""
    cleaned = _PII_NAME_RE.sub(r"\1[REDACTED NAME]", text or "")
    cleaned = _PII_UNIT_RE.sub(r"\1 [REDACTED UNIT]", cleaned)
    cleaned = _PII_PHONE_RE.sub("[REDACTED PHONE]", cleaned)
    cleaned = _PII_EMAIL_RE.sub("[REDACTED EMAIL]", cleaned)
    return cleaned.strip()


def classify_complaint_exclusion(row: dict[str, Any]) -> str | None:
    """Return a human-readable exclusion reason if a 311 row fails eligibility.

    Rejects:
    - Planted decoys (`DECOY-*`)
    - Non-residential properties (e.g., Commercial)
    - Closed complaints (`closed_date IS NOT NULL` or closed `inspection_status`)
    - No-violation complaints
    """
    reasons: list[str] = []

    request_id = str(row.get("request_id") or "").strip()
    if request_id.startswith("DECOY-"):
        reasons.append("Planted decoy test case (DECOY-*)")

    prop_type = (row.get("property_type") or "").strip()
    if prop_type != "Residential":
        reasons.append(f"Non-residential property_type='{prop_type or 'Unknown'}'")

    closed_date = row.get("closed_date")
    status = (row.get("inspection_status") or "").strip()
    status_lower = status.lower()
    if closed_date is not None:
        reasons.append(f"Case closed on {closed_date} (status='{status}')")
    elif status_lower.startswith("closed"):
        reasons.append(f"Closed inspection_status='{status}'")
    elif "no violation" in status_lower:
        reasons.append(f"No violation found (status='{status}')")

    return "; ".join(reasons) if reasons else None


def screen_relief_program_eligibility(
    *,
    residential_status: str,
    habitability_evidence: str,
    residential_tenants_only: bool,
    requires_open_habitability_case: bool,
    household_size: int | None = None,
    annual_income_usd: float | None = None,
    raw_bulletin_text: str = "",
) -> dict[str, Any]:
    """Deterministic Track 2 eligibility screening against actual bulletin rules.

    Reuses the Track 2 status taxonomy (`Potential match`, `Does not match`,
    `Needs more information`) without assuming missing household information.
    """
    res_status = (residential_status or "unknown").lower().strip()
    hab_status = (habitability_evidence or "unknown").lower().strip()

    reasons: list[str] = []
    missing: list[str] = []

    if residential_tenants_only:
        if res_status == "no":
            reasons.append("Program is restricted to residential tenants only.")
        elif res_status != "yes":
            missing.append("Confirmation of residential tenancy.")

    if requires_open_habitability_case:
        if hab_status == "missing":
            missing.append(
                "Verified open residential habitability complaint/case (file 311 or HPD inspection request)."
            )
        elif hab_status != "verified":
            missing.append("Verification of open residential habitability evidence.")

    bulletin_lower = (raw_bulletin_text or "").lower()
    if any(kw in bulletin_lower for kw in ("income", "fpl", "ami", "poverty")) and (
        household_size is None or annual_income_usd is None
    ):
        if household_size is None:
            missing.append("Household size (for income/FPL/AMI threshold review).")
        if annual_income_usd is None:
            missing.append("Approximate annual or monthly household income.")

    if reasons:
        status = "Does not match"
    elif missing:
        status = "Needs more information"
    else:
        status = "Potential match"
        reasons.append("Meets structured residential and habitability requirements; verify full bulletin rules with counselor.")

    return {
        "status": status,
        "reasons": reasons,
        "missing_information": missing,
        "note": "Preliminary screening only; never a guarantee of funding. Human review required.",
    }


def validate_navigator_response(
    payload: dict[str, Any] | NavigatorResponse,
) -> tuple[NavigatorResponse, list[str]]:
    """Validate a NavigatorResponse payload against schema and guardrail invariants.

    Returns the validated `NavigatorResponse` and a list of non-fatal warnings
    (raises `ValueError` on hard guardrail violations like planted decoys in
    eligible matches).
    """
    model = (
        payload
        if isinstance(payload, NavigatorResponse)
        else NavigatorResponse.model_validate(payload)
    )
    warnings: list[str] = []

    if model.details:
        for item in model.details.corroborated_311:
            if item.request_id.startswith("DECOY-"):
                raise ValueError(
                    f"Guardrail violation: planted decoy {item.request_id} appeared in corroborated_311."
                )
            if item.census_tract_geoid and (
                len(item.census_tract_geoid) != 11 or not item.census_tract_geoid.isdigit()
            ):
                warnings.append(
                    f"Non-11-char GEOID detected in corroborated_311: {item.census_tract_geoid!r}"
                )

        if model.details.tract_context:
            geoid = model.details.tract_context.census_tract_geoid
            if geoid and (len(geoid) != 11 or not geoid.isdigit()):
                warnings.append(
                    f"Non-11-char GEOID detected in tract_context: {geoid!r}"
                )
            if "[Modeled]" not in model.details.tract_context.provenance_badge:
                warnings.append("tract_context.provenance_badge missing '[Modeled]' label.")

        if "100-block" not in model.details.evidentiary_boundary.lower():
            warnings.append("evidentiary_boundary should distinguish 100-block vs. unit-level proof.")

    return model, warnings
