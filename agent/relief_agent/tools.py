def get_sample_relief_programs() -> dict:
    """Return fictional programs for development testing only."""

    return {
        "data_source": "SAMPLE DATA - NOT REAL PROGRAMS",
        "programs": [
            {
                "program_name": "Sample Emergency Housing Fund",
                "residential_tenants_only": True,
                "requires_open_habitability_case": True,
                "raw_bulletin_text":
                    "Requires verified open habitability evidence."
            },
            {
                "program_name": "Sample General Rent Relief",
                "residential_tenants_only": True,
                "requires_open_habitability_case": False,
                "raw_bulletin_text":
                    "Supports residential tenants with rent arrears."
            }
        ]
    }


def screen_relief_eligibility(
    residential_status: str,
    habitability_evidence: str,
    residential_tenants_only: bool,
    requires_open_habitability_case: bool
) -> dict:
    """Perform preliminary eligibility screening.

    Args:
        residential_status: yes, no, or unknown.
        habitability_evidence: verified, missing, or unknown.
            Verified requires trusted supporting evidence.
        residential_tenants_only: Flag from retrieved program.
        requires_open_habitability_case: Flag from retrieved program.
    """

    residential_status = residential_status.lower().strip()
    habitability_evidence = habitability_evidence.lower().strip()

    reasons = []
    missing = []

    if residential_tenants_only:
        if residential_status == "no":
            reasons.append("Program requires residential tenancy.")
        elif residential_status != "yes":
            missing.append("Residential tenancy confirmation.")

    if requires_open_habitability_case:
        if habitability_evidence != "verified":
            missing.append("Verified open habitability evidence.")

    if reasons:
        status = "Does not match"
    elif missing:
        status = "Needs more information"
    else:
        status = "Potential match"

    return {
        "status": status,
        "reasons": reasons,
        "missing_information": missing,
        "note": "Preliminary screening only. Review all bulletin rules."
    }