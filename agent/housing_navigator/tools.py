"""Custom domain tools for the Housing Stability & Eviction Prevention Navigator.

These tools wrap BigQuery Vector Search (AI.EMBED + VECTOR_SEARCH), hard
post-search relational eligibility rules, statute/relief bulletin matching,
fan-out-safe 4-quarter eviction aggregation, and post-output Equity Auditing.
"""

from __future__ import annotations

from datetime import date, datetime
from functools import lru_cache
import re
from typing import Any

from google.cloud import bigquery

from .config import AgentConfig, load_config

_SAFE_CONN_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_SAFE_ENDPOINT_RE = re.compile(r"^[A-Za-z0-9._/-]+$")


def _validate_literal(value: str, pattern: re.Pattern[str], label: str) -> str:
    if not pattern.fullmatch(value):
        raise ValueError(f"Invalid {label}: {value!r}")
    return value


@lru_cache(maxsize=4)
def _get_bq_client(project_id: str, location: str) -> bigquery.Client:
    return bigquery.Client(project=project_id, location=location)


def _client_and_cfg() -> tuple[bigquery.Client, AgentConfig]:
    cfg = load_config()
    if not cfg.project_id:
        raise RuntimeError(
            "GOOGLE_CLOUD_PROJECT is not configured. Set GOOGLE_CLOUD_PROJECT in agent/.env "
            "or your shell environment."
        )
    return _get_bq_client(cfg.project_id, cfg.bq_location), cfg


def _json_safe(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def _row_to_dict(row: bigquery.Row) -> dict[str, Any]:
    return {key: _json_safe(row[key]) for key in row.keys()}


def _normalize_geoid(geoid: str) -> str:
    cleaned = geoid.strip()
    if not cleaned:
        return ""
    if cleaned.isdigit() and len(cleaned) <= 11:
        return cleaned.zfill(11)
    return cleaned


def _classify_exclusion_reason(row: dict[str, Any]) -> str | None:
    """Return a human-readable exclusion reason if a 311 row fails eligibility."""
    reasons: list[str] = []
    prop_type = (row.get("property_type") or "").strip()
    if prop_type != "Residential":
        reasons.append(f"Non-residential property_type='{prop_type or 'Unknown'}'")

    closed_date = row.get("closed_date")
    status = (row.get("inspection_status") or "").strip()
    if closed_date is not None:
        reasons.append(f"Case closed on {closed_date} (status='{status}')")
    elif status.lower().startswith("closed"):
        reasons.append(f"Closed inspection_status='{status}'")

    return "; ".join(reasons) if reasons else None


def search_habitability_complaints(
    crisis_narrative: str,
    block_hint: str = "",
    census_tract_geoid: str = "",
    top_k: int = 18,
) -> dict[str, Any]:
    """Semantically search 100-block 311 narratives via BigQuery VECTOR_SEARCH and enforce eligibility rules.

    Runs exact brute-force cosine search (`AI.EMBED` + `VECTOR_SEARCH`) against
    `a4i_housing.complaints_embedded`, then separates eligible open residential
    habitability cases (`property_type = 'Residential' AND closed_date IS NULL`)
    from excluded near-miss records (including Commercial, Closed - Abated, and
    Closed - No Violation `DECOY-*` traps) so the coordinator can see both what
    qualified and why decoys were rejected.

    Args:
        crisis_narrative: Plain-language description of the tenant's reported
            habitability defects (e.g., "radiators stone cold, ceiling leaking
            onto kitchen breaker box").
        block_hint: Optional street or 100-block text hint (e.g., "400 Block"
            or street name) used to highlight proximate block matches.
        census_tract_geoid: Optional 11-character census tract GEOID string
            (leading zeros preserved) used to highlight same-tract matches.
        top_k: Number of raw semantic candidates to pull BEFORE relational
            filtering (clamped to 10..30; default 18 so decoys do not crowd out
            eligible matches).

    Returns:
        A dictionary containing eligible open residential matches, excluded
        near-miss candidates with explicit rejection reasons, and a
        `has_open_habitability_evidence` flag for relief eligibility routing.
    """
    narrative = crisis_narrative.strip()
    if not narrative:
        return {"error": "crisis_narrative must be a non-empty description."}

    client, cfg = _client_and_cfg()
    k = max(10, min(int(top_k), 30))
    target_geoid = _normalize_geoid(census_tract_geoid)
    block_needle = block_hint.strip().lower()

    vertex_conn = _validate_literal(
        cfg.vertex_connection, _SAFE_CONN_RE, "A4I_VERTEX_CONNECTION"
    )
    embedding_model = _validate_literal(
        cfg.embedding_model, _SAFE_ENDPOINT_RE, "A4I_EMBEDDING_MODEL"
    )

    sql = f"""
    SELECT
      base.request_id,
      base.metro_area,
      LPAD(CAST(base.census_tract_geoid AS STRING), 11, '0') AS census_tract_geoid,
      base.block_address,
      base.property_type,
      base.raw_complaint_type,
      base.inspection_status,
      base.closed_date,
      base.complaint_narrative,
      ROUND(distance, 4) AS cosine_distance,
      ROUND(1.0 - distance, 4) AS cosine_similarity
    FROM VECTOR_SEARCH(
      TABLE `{cfg.fq_dataset}.complaints_embedded`,
      'embedding',
      (
        SELECT AI.EMBED(
          @crisis_narrative,
          connection_id => '{vertex_conn}',
          endpoint => '{embedding_model}'
        ).result AS query_vec
      ),
      query_column_to_search => 'query_vec',
      top_k => {k},
      options => '{{"use_brute_force":true}}'
    )
    ORDER BY distance ASC
    """

    job_config = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ScalarQueryParameter("crisis_narrative", "STRING", narrative),
        ]
    )

    try:
        rows = [_row_to_dict(r) for r in client.query(sql, job_config=job_config).result()]
    except Exception as exc:  # noqa: BLE001
        return {
            "error": f"BigQuery VECTOR_SEARCH failed: {exc}",
            "hint": (
                f"Verify that `{cfg.fq_dataset}.complaints_embedded` exists and connection "
                f"`{cfg.vertex_connection}` has roles/aiplatform.user (see Section 13 of "
                "notebooks/c_housing_01_load_explore.ipynb)."
            ),
        }

    eligible: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []

    for row in rows:
        block_addr = (row.get("block_address") or "").lower()
        row["matches_target_tract"] = bool(
            target_geoid and row.get("census_tract_geoid") == target_geoid
        )
        row["matches_block_hint"] = bool(block_needle and block_needle in block_addr)
        row["is_planted_decoy"] = str(row.get("request_id") or "").startswith("DECOY-")

        reason = _classify_exclusion_reason(row)
        if reason is None:
            eligible.append(row)
        else:
            row["exclusion_reason"] = reason
            excluded.append(row)

    # Prioritize exact tract or block-hint matches first while keeping cosine order within tiers.
    eligible.sort(
        key=lambda r: (
            not r["matches_target_tract"],
            not r["matches_block_hint"],
            r.get("cosine_distance", 1.0),
        )
    )

    return {
        "metro_area": cfg.metro_area,
        "query": narrative,
        "raw_candidates_retrieved": len(rows),
        "eligible_open_residential_count": len(eligible),
        "excluded_candidates_count": len(excluded),
        "has_open_habitability_evidence": len(eligible) > 0,
        "silent_distress_alert": len(eligible) == 0,
        "eligible_open_residential": eligible[:8],
        "excluded_candidates": excluded[:8],
        "evidentiary_note": (
            "100-block 311 records corroborate block/building habitability history only; "
            "they do not verify an individual apartment lease or unit-level inspection."
        ),
    }


def match_relief_programs_and_statutes(
    has_open_habitability_case: bool,
    is_residential_tenant: bool = True,
) -> dict[str, Any]:
    """Match local emergency rental relief programs and housing statutes for the metro.

    Enforces structured eligibility flags (`requires_open_habitability_case` and
    `residential_tenants_only`) from `rental_relief_program_bulletins` and
    returns all local habitability, escrow, and anti-retaliation summaries from
    `municipal_housing_ordinance_statutes`.

    Args:
        has_open_habitability_case: True if an open residential 311 or
            code-enforcement habitability case was corroborated; False otherwise
            (routes household to general stabilization funds).
        is_residential_tenant: True for residential households; False for
            commercial disputes.

    Returns:
        Eligible and ineligible relief programs (with reasons) plus local
        housing statute citations and provenance.
    """
    client, cfg = _client_and_cfg()

    bulletins_sql = f"""
    SELECT
      bulletin_id,
      metro_area,
      service_region,
      program_name,
      administering_agency,
      funding_stream,
      requires_open_habitability_case,
      residential_tenants_only,
      raw_bulletin_text,
      intake_url,
      effective_date,
      data_provenance
    FROM `{cfg.fq_dataset}.rental_relief_program_bulletins`
    ORDER BY requires_open_habitability_case DESC, program_name ASC
    """

    statutes_sql = f"""
    SELECT
      statute_section_id,
      metro_area,
      jurisdiction,
      code_citation,
      ordinance_title,
      raw_statute_text,
      data_provenance
    FROM `{cfg.fq_dataset}.municipal_housing_ordinance_statutes`
    ORDER BY statute_section_id ASC
    """

    bulletins = [_row_to_dict(r) for r in client.query(bulletins_sql).result()]
    statutes = [_row_to_dict(r) for r in client.query(statutes_sql).result()]

    eligible_programs: list[dict[str, Any]] = []
    ineligible_programs: list[dict[str, Any]] = []

    for prog in bulletins:
        blockers: list[str] = []
        if prog.get("residential_tenants_only") and not is_residential_tenant:
            blockers.append("Restricted to residential tenants only")
        if prog.get("requires_open_habitability_case") and not has_open_habitability_case:
            blockers.append(
                "Requires an active, unclosed residential habitability complaint/case"
            )

        if blockers:
            prog["ineligibility_reason"] = "; ".join(blockers)
            ineligible_programs.append(prog)
        else:
            eligible_programs.append(prog)

    return {
        "metro_area": cfg.metro_area,
        "inputs": {
            "has_open_habitability_case": has_open_habitability_case,
            "is_residential_tenant": is_residential_tenant,
        },
        "eligible_programs": eligible_programs,
        "ineligible_programs": ineligible_programs,
        "applicable_statutes": statutes,
        "fallback_guidance": (
            None
            if has_open_habitability_case
            else (
                "No open residential habitability case was corroborated yet. Prioritize "
                "eligible general arrears funds (requires_open_habitability_case = FALSE) "
                "while helping the tenant file a new 311 inspection request to unlock "
                "habitability-contingent funds."
            )
        ),
    }


def get_tract_displacement_context(
    census_tract_geoid: str = "",
    limit: int = 10,
) -> dict[str, Any]:
    """Fetch fan-out-safe rent burden, modeled annual eviction filings, and open 311 counts.

    Pre-aggregates `court_eviction_filings` across its 4 quarterly rows per
    tract before joining to `acs_tract_housing_tenure` and open residential 311
    counts—preventing the 4x join inflation trap. Deliberately excludes all
    `audit_*` demographic columns so protected attributes never enter triage.

    Args:
        census_tract_geoid: Optional 11-character census tract GEOID string.
            When provided, returns that tract alongside metro-wide baselines.
            When empty, returns the top compounding hotspot tracts and top
            "silent distress" tracts (high filings, <= 1 open residential 311).
        limit: Maximum rows to return in metro-wide hotspot/silent-distress
            views (clamped to 1..25; default 10).

    Returns:
        Tract-level displacement context, metro baseline comparison, and
        explicit provenance labels distinguishing real ACS/311 data from
        `[Modeled]` eviction filings.
    """
    client, cfg = _client_and_cfg()
    target_geoid = _normalize_geoid(census_tract_geoid)
    row_limit = max(1, min(int(limit), 25))

    base_cte = f"""
    WITH annual_filings AS (
      SELECT
        LPAD(CAST(census_tract_geoid AS STRING), 11, '0') AS census_tract_geoid,
        COUNT(DISTINCT reporting_quarter) AS quarters_aggregated,
        SUM(nonpayment_filings_count) AS annual_nonpayment_filings,
        SUM(holdover_or_no_fault_filings_count) AS annual_holdover_filings,
        SUM(nonpayment_filings_count + holdover_or_no_fault_filings_count) AS annual_filings_total,
        SUM(default_judgments_count) AS annual_defaults_total,
        ROUND(AVG(median_claimed_arrears_usd), 0) AS avg_claimed_arrears_usd
      FROM `{cfg.fq_dataset}.court_eviction_filings`
      GROUP BY 1
    ),
    open_res_311 AS (
      SELECT
        LPAD(CAST(census_tract_geoid AS STRING), 11, '0') AS census_tract_geoid,
        COUNT(*) AS open_residential_311_count
      FROM `{cfg.fq_dataset}.municipal_311_housing_complaints`
      WHERE property_type = 'Residential'
        AND closed_date IS NULL
        AND NOT STARTS_WITH(request_id, 'DECOY-')
      GROUP BY 1
    ),
    tract_summary AS (
      SELECT
        LPAD(CAST(a.census_tract_geoid AS STRING), 11, '0') AS census_tract_geoid,
        a.metro_area,
        a.county_name,
        a.total_population,
        a.renter_occupied_units,
        a.median_household_income,
        a.median_gross_rent,
        a.renter_hh_rent_30_to_49_pct_count,
        a.renter_hh_rent_50_pct_plus_count,
        ROUND(SAFE_DIVIDE(a.renter_hh_rent_50_pct_plus_count, a.renter_occupied_units) * 100, 1)
          AS severe_rent_burden_pct,
        ROUND(a.poverty_rate * 100, 1) AS poverty_pct,
        ROUND(a.no_vehicle_rate * 100, 1) AS no_vehicle_pct,
        COALESCE(f.quarters_aggregated, 0) AS quarters_aggregated,
        COALESCE(f.annual_nonpayment_filings, 0) AS annual_nonpayment_filings_modeled,
        COALESCE(f.annual_holdover_filings, 0) AS annual_holdover_filings_modeled,
        COALESCE(f.annual_filings_total, 0) AS annual_filings_total_modeled,
        COALESCE(f.annual_defaults_total, 0) AS annual_defaults_total_modeled,
        COALESCE(f.avg_claimed_arrears_usd, 0) AS avg_claimed_arrears_usd_modeled,
        COALESCE(c.open_residential_311_count, 0) AS open_residential_311_count
      FROM `{cfg.fq_dataset}.acs_tract_housing_tenure` AS a
      LEFT JOIN annual_filings AS f
        ON LPAD(CAST(a.census_tract_geoid AS STRING), 11, '0') = f.census_tract_geoid
      LEFT JOIN open_res_311 AS c
        ON LPAD(CAST(a.census_tract_geoid AS STRING), 11, '0') = c.census_tract_geoid
    )
    """

    baseline_sql = (
        base_cte
        + """
        SELECT
          COUNT(*) AS total_tracts,
          SUM(renter_occupied_units) AS total_renter_units,
          ROUND(SAFE_DIVIDE(SUM(renter_hh_rent_50_pct_plus_count), SUM(renter_occupied_units)) * 100, 1)
            AS metro_severe_rent_burden_pct,
          ROUND(AVG(median_gross_rent), 0) AS metro_avg_median_rent_usd,
          SUM(annual_filings_total_modeled) AS metro_annual_filings_modeled,
          ROUND(AVG(annual_filings_total_modeled), 1) AS metro_avg_filings_per_tract_modeled,
          SUM(open_residential_311_count) AS metro_open_residential_311_total
        FROM tract_summary
        """
    )
    baseline = [_row_to_dict(r) for r in client.query(baseline_sql).result()][0]

    provenance = {
        "acs_tract_housing_tenure": "Real public US Census ACS 5-Year estimates (B25070 & B19013).",
        "municipal_311_housing_complaints": (
            "Real public 100-block municipal 311 complaints (excluding 9 [Planted Case] decoys)."
        ),
        "court_eviction_filings": (
            "[Modeled] Quarterly tract filings (4 quarters pre-aggregated to annual totals) "
            "calibrated to county civil-court baselines; NOT live personal court dockets."
        ),
    }

    if target_geoid:
        tract_sql = (
            base_cte
            + """
            SELECT * FROM tract_summary
            WHERE census_tract_geoid = @geoid
            """
        )
        job_cfg = bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ScalarQueryParameter("geoid", "STRING", target_geoid)
            ]
        )
        matches = [_row_to_dict(r) for r in client.query(tract_sql, job_config=job_cfg).result()]
        return {
            "metro_area": cfg.metro_area,
            "requested_tract_geoid": target_geoid,
            "tract": matches[0] if matches else None,
            "metro_baseline": baseline,
            "data_provenance": provenance,
        }

    hotspots_sql = (
        base_cte
        + """
        SELECT * FROM tract_summary
        ORDER BY open_residential_311_count DESC, annual_filings_total_modeled DESC
        LIMIT @row_limit
        """
    )
    silent_sql = (
        base_cte
        + """
        SELECT * FROM tract_summary
        WHERE open_residential_311_count <= 1
        ORDER BY annual_filings_total_modeled DESC, severe_rent_burden_pct DESC
        LIMIT @row_limit
        """
    )
    limit_cfg = bigquery.QueryJobConfig(
        query_parameters=[bigquery.ScalarQueryParameter("row_limit", "INT64", row_limit)]
    )

    hotspots = [_row_to_dict(r) for r in client.query(hotspots_sql, job_config=limit_cfg).result()]
    silent = [_row_to_dict(r) for r in client.query(silent_sql, job_config=limit_cfg).result()]

    return {
        "metro_area": cfg.metro_area,
        "metro_baseline": baseline,
        "compounding_hotspots": hotspots,
        "silent_distress_tracts": silent,
        "data_provenance": provenance,
    }


def run_post_output_equity_audit(selected_tract_geoids: list[str]) -> dict[str, Any]:
    """Run a post-output Equity Audit comparing selected tracts to the metro baseline.

    IMPORTANT RESPONSIBLE-AI RULE: Call this tool ONLY AFTER triage or outreach
    selection has already been completed using non-demographic housing need
    criteria. Never feed `audit_*` demographic shares back into scoring or
    eligibility decisions.

    Args:
        selected_tract_geoids: List of 11-character census tract GEOIDs already
            selected or prioritized by the triage/outreach workflow.

    Returns:
        Comparison of `audit_*` demographic shares, severe rent burden, and
        `no_vehicle_rate` between the selected tracts, the metro baseline, and
        high-filing "silent distress" tracts (`<= 1` open residential 311).
    """
    normalized = [_normalize_geoid(g) for g in selected_tract_geoids if g and g.strip()]
    if not normalized:
        return {
            "error": "Provide at least one selected census_tract_geoid to audit."
        }

    client, cfg = _client_and_cfg()

    sql = f"""
    WITH annual_filings AS (
      SELECT
        LPAD(CAST(census_tract_geoid AS STRING), 11, '0') AS census_tract_geoid,
        SUM(nonpayment_filings_count + holdover_or_no_fault_filings_count) AS annual_filings_total
      FROM `{cfg.fq_dataset}.court_eviction_filings`
      GROUP BY 1
    ),
    open_res_311 AS (
      SELECT
        LPAD(CAST(census_tract_geoid AS STRING), 11, '0') AS census_tract_geoid,
        COUNT(*) AS open_residential_311_count
      FROM `{cfg.fq_dataset}.municipal_311_housing_complaints`
      WHERE property_type = 'Residential'
        AND closed_date IS NULL
        AND NOT STARTS_WITH(request_id, 'DECOY-')
      GROUP BY 1
    ),
    joined AS (
      SELECT
        LPAD(CAST(a.census_tract_geoid AS STRING), 11, '0') AS census_tract_geoid,
        SAFE_DIVIDE(a.renter_hh_rent_50_pct_plus_count, a.renter_occupied_units) AS severe_burden_share,
        a.no_vehicle_rate,
        a.audit_black_share,
        a.audit_hispanic_share,
        a.audit_asian_share,
        a.audit_indigenous_share,
        a.audit_white_share,
        COALESCE(f.annual_filings_total, 0) AS annual_filings_total,
        COALESCE(c.open_residential_311_count, 0) AS open_residential_311_count,
        LPAD(CAST(a.census_tract_geoid AS STRING), 11, '0') IN UNNEST(@selected_geoids) AS is_selected
      FROM `{cfg.fq_dataset}.acs_tract_housing_tenure` AS a
      LEFT JOIN annual_filings AS f
        ON LPAD(CAST(a.census_tract_geoid AS STRING), 11, '0') = f.census_tract_geoid
      LEFT JOIN open_res_311 AS c
        ON LPAD(CAST(a.census_tract_geoid AS STRING), 11, '0') = c.census_tract_geoid
    )
    SELECT
      'selected_tracts' AS cohort,
      COUNT(*) AS tract_count,
      ROUND(AVG(severe_burden_share) * 100, 1) AS avg_severe_rent_burden_pct,
      ROUND(AVG(no_vehicle_rate) * 100, 1) AS avg_no_vehicle_pct,
      ROUND(AVG(audit_black_share) * 100, 1) AS avg_audit_black_pct,
      ROUND(AVG(audit_hispanic_share) * 100, 1) AS avg_audit_hispanic_pct,
      ROUND(AVG(audit_asian_share) * 100, 1) AS avg_audit_asian_pct,
      ROUND(AVG(audit_indigenous_share) * 100, 1) AS avg_audit_indigenous_pct,
      ROUND(AVG(audit_white_share) * 100, 1) AS avg_audit_white_pct,
      ROUND(AVG(open_residential_311_count), 1) AS avg_open_res_311,
      ROUND(AVG(annual_filings_total), 1) AS avg_annual_filings_modeled
    FROM joined
    WHERE is_selected
    UNION ALL
    SELECT
      'metro_baseline' AS cohort,
      COUNT(*) AS tract_count,
      ROUND(AVG(severe_burden_share) * 100, 1),
      ROUND(AVG(no_vehicle_rate) * 100, 1),
      ROUND(AVG(audit_black_share) * 100, 1),
      ROUND(AVG(audit_hispanic_share) * 100, 1),
      ROUND(AVG(audit_asian_share) * 100, 1),
      ROUND(AVG(audit_indigenous_share) * 100, 1),
      ROUND(AVG(audit_white_share) * 100, 1),
      ROUND(AVG(open_residential_311_count), 1),
      ROUND(AVG(annual_filings_total), 1)
    FROM joined
    UNION ALL
    SELECT
      'silent_distress_unselected' AS cohort,
      COUNT(*) AS tract_count,
      ROUND(AVG(severe_burden_share) * 100, 1),
      ROUND(AVG(no_vehicle_rate) * 100, 1),
      ROUND(AVG(audit_black_share) * 100, 1),
      ROUND(AVG(audit_hispanic_share) * 100, 1),
      ROUND(AVG(audit_asian_share) * 100, 1),
      ROUND(AVG(audit_indigenous_share) * 100, 1),
      ROUND(AVG(audit_white_share) * 100, 1),
      ROUND(AVG(open_residential_311_count), 1),
      ROUND(AVG(annual_filings_total), 1)
    FROM joined
    WHERE NOT is_selected
      AND open_residential_311_count <= 1
    """

    job_cfg = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ArrayQueryParameter("selected_geoids", "STRING", normalized)
        ]
    )
    cohorts = [_row_to_dict(r) for r in client.query(sql, job_config=job_cfg).result()]

    return {
        "metro_area": cfg.metro_area,
        "audited_tract_geoids": normalized,
        "cohort_comparison": cohorts,
        "governance_reminder": (
            "Post-output audit only. Use these disparities to design proactive outreach "
            "(e.g., mobile clinics or non-311 referral partners in silent-distress tracts), "
            "NOT to gate or rank individual eligibility."
        ),
    }
