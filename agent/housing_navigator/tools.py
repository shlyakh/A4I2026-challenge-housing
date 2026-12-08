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
from .validation import (
    classify_complaint_exclusion,
    normalize_geoid,
    screen_relief_program_eligibility,
    scrub_public_311_text,
)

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
    return normalize_geoid(geoid)


def _classify_exclusion_reason(row: dict[str, Any]) -> str | None:
    """Return a human-readable exclusion reason if a 311 row fails eligibility."""
    return classify_complaint_exclusion(row)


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
    Closed - No Violation `DECOY-*` traps). When a block is supplied, add matching
    block records to the candidates and count only that block as corroboration.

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
    block_needle = re.sub(r"\bblock of\b", "block", " ".join(block_hint.lower().split()))

    vertex_conn = _validate_literal(
        cfg.vertex_connection, _SAFE_CONN_RE, "A4I_VERTEX_CONNECTION"
    )
    embedding_model = _validate_literal(
        cfg.embedding_model, _SAFE_ENDPOINT_RE, "A4I_EMBEDDING_MODEL"
    )

    sql = f"""
    WITH query_embedding AS (
      SELECT AI.EMBED(
        @crisis_narrative,
        connection_id => '{vertex_conn}',
        endpoint => '{embedding_model}'
      ).result AS query_vec
    ),
    semantic_candidates AS (
      SELECT base, distance
      FROM VECTOR_SEARCH(
        TABLE `{cfg.fq_dataset}.complaints_embedded`,
        'embedding',
        (SELECT query_vec FROM query_embedding),
        query_column_to_search => 'query_vec',
        top_k => {k},
        distance_type => 'COSINE',
        options => '{{"use_brute_force":true}}'
      )
    ),
    block_candidates AS (
      SELECT b AS base, ML.DISTANCE(b.embedding, query_vec, 'COSINE') AS distance
      FROM `{cfg.fq_dataset}.complaints_embedded` AS b
      CROSS JOIN query_embedding
      WHERE @block_needle != ''
        AND STRPOS(REPLACE(LOWER(b.block_address), 'block of ', 'block '), @block_needle) > 0
        AND query_vec IS NOT NULL
    )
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
    FROM (
      SELECT * FROM semantic_candidates
      UNION ALL
      SELECT * FROM block_candidates
    )
    QUALIFY ROW_NUMBER() OVER (PARTITION BY base.request_id ORDER BY distance) = 1
    ORDER BY distance ASC
    """

    job_config = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ScalarQueryParameter("crisis_narrative", "STRING", narrative),
            bigquery.ScalarQueryParameter("block_needle", "STRING", block_needle),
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
        block_addr = re.sub(r"\bblock of\b", "block", (row.get("block_address") or "").lower())
        row["matches_target_tract"] = bool(
            target_geoid and row.get("census_tract_geoid") == target_geoid
        )
        row["matches_block_hint"] = bool(block_needle and block_needle in block_addr)
        row["is_planted_decoy"] = str(row.get("request_id") or "").startswith("DECOY-")

        reason = _classify_exclusion_reason(row)
        if reason is not None:
            row["exclusion_reason"] = reason
            excluded.append(row)
        elif not block_needle or row["matches_block_hint"]:
            eligible.append(row)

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


def get_applicable_statutes(include_byod_rules: bool = True) -> dict[str, Any]:
    """Retrieve applicable housing statutes and verified operational rules from BigQuery.

    Queries `municipal_housing_ordinance_statutes` and, if present in the
    dataset, `byod_rules` (noting `verified_by_human` status).
    """
    client, cfg = _client_and_cfg()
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
    statutes = [_row_to_dict(r) for r in client.query(statutes_sql).result()]

    byod_rules: list[dict[str, Any]] = []
    if include_byod_rules:
        byod_sql = f"""
        SELECT
          rule_id,
          rule_title,
          citation,
          rule_text,
          applies_when,
          source_url,
          verified_by_human,
          data_provenance
        FROM `{cfg.fq_dataset}.byod_rules`
        ORDER BY rule_id ASC
        """
        try:
            byod_rules = [_row_to_dict(r) for r in client.query(byod_sql).result()]
        except Exception:  # noqa: BLE001
            byod_rules = []

    return {
        "metro_area": cfg.metro_area,
        "applicable_statutes": statutes,
        "byod_operational_rules": byod_rules,
        "evidentiary_note": (
            "Statute citations apply to residential habitability and eviction defense; "
            "100-block 311 records alone do not prove unit-level lease or inspection facts."
        ),
    }


def evaluate_rental_relief_eligibility(
    residential_status: str = "yes",
    habitability_evidence: str = "unknown",
    household_size: int | None = None,
    annual_income_usd: float | None = None,
    days_until_hearing: int | None = None,
) -> dict[str, Any]:
    """Retrieve real rental relief programs from BigQuery and run deterministic Track 2 screening.

    Args:
        residential_status: 'yes', 'no', or 'unknown'.
        habitability_evidence: 'verified', 'missing', or 'unknown'.
        household_size: Optional integer household size (never assumed).
        annual_income_usd: Optional annual household income in USD (never assumed).
        days_until_hearing: Optional days until scheduled court hearing.

    Returns:
        Programs grouped into `potential_matches`, `needs_more_information`, and
        `does_not_match` with reasoning, missing information, `intake_url`s, and
        alternative relief guidance when open habitability proof is missing.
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
    ORDER BY requires_open_habitability_case ASC, program_name ASC
    """
    bulletins = [_row_to_dict(r) for r in client.query(bulletins_sql).result()]

    potential_matches: list[dict[str, Any]] = []
    needs_more_information: list[dict[str, Any]] = []
    does_not_match: list[dict[str, Any]] = []

    for prog in bulletins:
        screening = screen_relief_program_eligibility(
            residential_status=residential_status,
            habitability_evidence=habitability_evidence,
            residential_tenants_only=bool(prog.get("residential_tenants_only")),
            requires_open_habitability_case=bool(
                prog.get("requires_open_habitability_case")
            ),
            household_size=household_size,
            annual_income_usd=annual_income_usd,
            raw_bulletin_text=str(prog.get("raw_bulletin_text") or ""),
        )
        enriched = {
            **prog,
            "eligibility_status": screening["status"],
            "eligibility_reasoning": screening["reasons"],
            "missing_information": screening["missing_information"],
            "screening_note": screening["note"],
        }
        if screening["status"] == "Potential match":
            potential_matches.append(enriched)
        elif screening["status"] == "Needs more information":
            needs_more_information.append(enriched)
        else:
            does_not_match.append(enriched)

    hab_norm = (habitability_evidence or "unknown").lower().strip()
    alternative_guidance = None
    if hab_norm != "verified":
        general_names = [
            p["program_name"]
            for p in (potential_matches + needs_more_information)
            if not p.get("requires_open_habitability_case")
        ]
        alternative_guidance = (
            "No verified open residential habitability complaint is on record. "
            f"Prioritize general arrears/prevention programs ({', '.join(general_names) or 'none matched'}) "
            "while helping the tenant file a 311 inspection request and gather photos, repair texts, "
            "and rent ledgers to unlock habitability-contingent funds."
        )

    return {
        "metro_area": cfg.metro_area,
        "inputs": {
            "residential_status": residential_status,
            "habitability_evidence": habitability_evidence,
            "household_size": household_size,
            "annual_income_usd": annual_income_usd,
            "days_until_hearing": days_until_hearing,
        },
        "potential_matches": potential_matches,
        "needs_more_information": needs_more_information,
        "does_not_match": does_not_match,
        "alternative_relief_guidance": alternative_guidance,
        "guardrail_note": (
            "Preliminary eligibility screening only; never guarantee funding or legal outcomes. "
            "Human counselor/attorney review required."
        ),
    }


def match_relief_programs_and_statutes(
    has_open_habitability_case: bool,
    is_residential_tenant: bool = True,
) -> dict[str, Any]:
    """Match local emergency rental relief programs and housing statutes for the metro."""
    relief = evaluate_rental_relief_eligibility(
        residential_status="yes" if is_residential_tenant else "no",
        habitability_evidence="verified" if has_open_habitability_case else "missing",
    )
    statutes_res = get_applicable_statutes(include_byod_rules=False)

    eligible_programs = relief["potential_matches"]
    ineligible_programs = []
    for prog in relief["needs_more_information"] + relief["does_not_match"]:
        reasons = prog.get("eligibility_reasoning") or prog.get("missing_information") or []
        prog_copy = {**prog, "ineligibility_reason": "; ".join(reasons)}
        ineligible_programs.append(prog_copy)

    return {
        "metro_area": relief["metro_area"],
        "inputs": {
            "has_open_habitability_case": has_open_habitability_case,
            "is_residential_tenant": is_residential_tenant,
        },
        "eligible_programs": eligible_programs,
        "ineligible_programs": ineligible_programs,
        "applicable_statutes": statutes_res["applicable_statutes"],
        "fallback_guidance": relief["alternative_relief_guidance"],
    }


def _fetch_byod_tract_insights(
    client: bigquery.Client, cfg: AgentConfig, target_geoid: str
) -> dict[str, Any] | None:
    """Optionally enrich a tract with NYC BYOD HPD/PLUTO/CONH aggregates if loaded."""
    if not target_geoid:
        return None
    sql = f"""
    WITH hpd AS (
      SELECT
        LPAD(CAST(census_tract_geoid AS STRING), 11, '0') AS census_tract_geoid,
        COUNT(*) AS byod_open_hpd_buildings,
        SUM(COALESCE(open_c, 0)) AS byod_open_hpd_class_c,
        SUM(COALESCE(open_rent_impairing, 0)) AS byod_open_rent_impairing
      FROM `{cfg.fq_dataset}.byod_hpd_open_bldg`
      WHERE LPAD(CAST(census_tract_geoid AS STRING), 11, '0') = @geoid
      GROUP BY 1
    ),
    pluto AS (
      SELECT
        LPAD(CAST(h.census_tract_geoid AS STRING), 11, '0') AS census_tract_geoid,
        ROUND(AVG(p.unitsres), 1) AS byod_avg_unitsres
      FROM `{cfg.fq_dataset}.byod_hpd_open_bldg` AS h
      INNER JOIN `{cfg.fq_dataset}.byod_pluto_residential_lots` AS p
        ON LPAD(CAST(h.bbl AS STRING), 10, '0') = LPAD(CAST(p.bbl AS STRING), 10, '0')
      WHERE LPAD(CAST(h.census_tract_geoid AS STRING), 11, '0') = @geoid
      GROUP BY 1
    ),
    conh AS (
      SELECT
        LPAD(CAST(h.census_tract_geoid AS STRING), 11, '0') AS census_tract_geoid,
        COUNT(DISTINCT c.bbl) AS byod_conh_buildings
      FROM `{cfg.fq_dataset}.byod_hpd_open_bldg` AS h
      INNER JOIN `{cfg.fq_dataset}.byod_hpd_conh` AS c
        ON LPAD(CAST(h.bbl AS STRING), 10, '0') = LPAD(CAST(c.bbl AS STRING), 10, '0')
      WHERE LPAD(CAST(h.census_tract_geoid AS STRING), 11, '0') = @geoid
      GROUP BY 1
    )
    SELECT
      h.byod_open_hpd_buildings,
      h.byod_open_hpd_class_c,
      h.byod_open_rent_impairing,
      p.byod_avg_unitsres,
      COALESCE(c.byod_conh_buildings, 0) AS byod_conh_buildings
    FROM hpd AS h
    LEFT JOIN pluto AS p USING (census_tract_geoid)
    LEFT JOIN conh AS c USING (census_tract_geoid)
    """
    job_cfg = bigquery.QueryJobConfig(
        query_parameters=[bigquery.ScalarQueryParameter("geoid", "STRING", target_geoid)]
    )
    try:
        rows = [_row_to_dict(r) for r in client.query(sql, job_config=job_cfg).result()]
        return rows[0] if rows else None
    except Exception:  # noqa: BLE001
        return None


def get_neighborhood_context(
    census_tract_geoid: str = "",
    limit: int = 10,
) -> dict[str, Any]:
    """Reusable Neighborhood Context skill/tool: rent burden, 311s, modeled filings, NYC baseline, and BYOD insights.

    Pre-aggregates `court_eviction_filings` across its 4 quarterly rows per
    tract before joining to `acs_tract_housing_tenure` and open residential 311
    counts—preventing the 4x join inflation trap. Deliberately excludes all
    `audit_*` demographic columns so protected attributes never enter triage.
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
        byod_insights = _fetch_byod_tract_insights(client, cfg, target_geoid)
        tract_row = matches[0] if matches else None
        if tract_row and byod_insights:
            tract_row = {**tract_row, **byod_insights}
        return {
            "metro_area": cfg.metro_area,
            "requested_tract_geoid": target_geoid,
            "tract": tract_row,
            "byod_insights": byod_insights,
            "metro_baseline": baseline,
            "data_provenance": provenance,
            "neighborhood_caveat": (
                "Neighborhood-level context is not proof of individual household circumstances."
            ),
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
        "neighborhood_caveat": (
            "Neighborhood-level context is not proof of individual household circumstances."
        ),
    }


def get_tract_displacement_context(
    census_tract_geoid: str = "",
    limit: int = 10,
) -> dict[str, Any]:
    """Alias for `get_neighborhood_context` preserved for frontend activity labels."""
    return get_neighborhood_context(census_tract_geoid=census_tract_geoid, limit=limit)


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


_PII_NAME_RE = re.compile(
    r"(?i)\b(my\s+name\s+is\s+|property\s+manager,?\s+)"
    r"[A-Z][A-Za-z'\-]+(?:\s+[A-Z][A-Za-z'\-]+){0,2}"
)
_PII_UNIT_RE = re.compile(
    r"(?i)\b(dwelling\s+unit|apt\.?|apartment|room|rm\.?|suite|ste\.?)\s*[:#]?\s*"
    r"\d+[A-Za-z]?(?:\s*(?:,|and)\s*\d+[A-Za-z]?)*"
)
_PII_PHONE_RE = re.compile(r"\b(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b")

_HAZARD_CATALOG: list[tuple[str, str, tuple[str, ...], list[str]]] = [
    (
        "Heat / Hot Water Outage",
        "Life-Safety Emergency",
        ("heat", "radiator", "boiler", "furnace", "cold", "hot water", "freezing"),
        [
            "Timestamped photo of an indoor thermometer showing room temperature alongside a clock/date.",
            "Log of consecutive days/hours without heat or hot water (note outdoor temperatures).",
            "Copies/screenshots of written texts, emails, or repair requests sent to the landlord/management.",
        ],
    ),
    (
        "Electrical / Water Intrusion Hazard",
        "Life-Safety Emergency",
        ("electrical", "breaker", "fuse", "spark", "arcing", "wiring", "outlet", "panel"),
        [
            "Well-lit timestamped photos or short video of water dripping near the breaker panel, outlets, or fixtures (keep safe distance).",
            "Record of tripped breakers, power loss, or burning smell dates.",
            "Any prior landlord notices or utility/fire-department incident numbers.",
        ],
    ),
    (
        "Sewage / Plumbing Backup",
        "Life-Safety Emergency",
        ("sewage", "sewer", "raw", "toilet", "overflow", "drain", "pipe", "plumbing"),
        [
            "Timestamped photos of standing water, sewage backup, or non-functioning bathroom/kitchen fixtures.",
            "Timeline of when the backup started and every notice given to property management.",
        ],
    ),
    (
        "Mold / Structural Moisture & Leak",
        "Severe Habitability",
        ("mold", "mildew", "leak", "ceiling", "roof", "damp", "water damage", "collapse"),
        [
            "Wide and close-up timestamped photos of visible mold growth, ceiling sagging, or active leaks (include a ruler or object for scale).",
            "Medical notes or inhaler/clinic visit records if household members experience respiratory symptoms (for attorney review only—do NOT attach to public 311 logs).",
        ],
    ),
    (
        "Pest / Rodent Infestation",
        "Habitability Violation",
        ("rat", "mouse", "mice", "rodent", "roach", "cockroach", "bedbug", "pest", "vermin"),
        [
            "Timestamped photos of droppings, entry holes around pipes/baseboards, or infestation evidence.",
            "Record of prior extermination requests and whether the landlord responded.",
        ],
    ),
]


def _scrub_public_311_text(text: str) -> str:
    return scrub_public_311_text(text)


def draft_311_inspection_packet(
    crisis_narrative: str,
    block_address_hint: str = "",
    days_until_hearing: int | None = None,
) -> dict[str, Any]:
    """Draft a PII-safe 311 inspection request and pre-hearing evidence checklist.

    Use this fallback tool when `search_habitability_complaints` finds zero open
    residential 311 records on or near the tenant's block ("silent distress").
    It maps plain-language complaints to municipal code categories, strips
    citizen PII before drafting public 311 text, and tailors pre-hearing
    evidence collection to the hearing deadline.

    Args:
        crisis_narrative: Plain-language description of the tenant's reported
            habitability defects.
        block_address_hint: Optional 100-block or street reference (never pass
            exact tenant names or apartment numbers).
        days_until_hearing: Optional integer number of days until the scheduled
            court hearing (e.g., 3 for a Monday hearing on Friday).

    Returns:
        Structured 311 filing draft, detected municipal hazard categories,
        urgency tier, photo/evidence checklist, and interim relief routing note.
    """
    raw_text = crisis_narrative.strip()
    if not raw_text:
        return {"error": "crisis_narrative must be non-empty."}

    cfg = load_config()
    scrubbed_narrative = _scrub_public_311_text(raw_text)
    lowered = scrubbed_narrative.lower()

    matched_categories: list[dict[str, str]] = []
    checklist: list[str] = []
    seen_items: set[str] = set()

    for category, severity, keywords, items in _HAZARD_CATALOG:
        if any(kw in lowered for kw in keywords):
            matched_categories.append({"category": category, "severity": severity})
            for item in items:
                if item not in seen_items:
                    seen_items.add(item)
                    checklist.append(item)

    if not matched_categories:
        matched_categories.append(
            {"category": "General Residential Habitability / Code Enforcement", "severity": "Habitability Violation"}
        )
        checklist.append(
            "Timestamped wide and close-up photos of each reported defect plus written repair requests sent to the landlord."
        )

    checklist.extend(
        [
            "Lease agreement, rent receipts/ledger, and the 3-day/court nonpayment notice for the supervising attorney.",
            "Save the 311 service-request confirmation number immediately upon filing so it can unlock habitability-contingent relief funds.",
        ]
    )

    if days_until_hearing is not None and days_until_hearing <= 3:
        urgency_tier = "CRITICAL (<= 72 hours to hearing)"
        filing_strategy = (
            "File an emergency 311 inspection request TODAY and request an expedited code inspection; "
            "simultaneously submit an application to an eligible general arrears fund "
            "(requires_open_habitability_case = FALSE) and bring the 311 confirmation number plus "
            "timestamped photos to the supervising attorney before court."
        )
    elif days_until_hearing is not None and days_until_hearing <= 14:
        urgency_tier = "HIGH (4-14 days to hearing)"
        filing_strategy = (
            "File the 311 inspection request immediately so an inspector can log an open violation "
            "before the hearing date, while initiating a general arrears relief application in parallel."
        )
    else:
        urgency_tier = "STANDARD (> 14 days or hearing date unscheduled)"
        filing_strategy = (
            "File the 311 inspection request to create an official municipal code record, document "
            "landlord repair-deadline compliance under local statute, and apply for general arrears "
            "assistance immediately while the inspection is pending."
        )

    block_ref = _scrub_public_311_text(block_address_hint) if block_address_hint else "[100-Block Address Pending Coordinator Confirmation]"
    category_names = ", ".join(c["category"] for c in matched_categories)

    return {
        "metro_area": cfg.metro_area,
        "urgency_tier": urgency_tier,
        "days_until_hearing": days_until_hearing,
        "detected_hazard_categories": matched_categories,
        "pii_safe_311_draft": {
            "property_type": "Residential",
            "location_reference": block_ref,
            "suggested_complaint_type": category_names,
            "draft_narrative": (
                f"Active residential habitability complaint ({category_names}) reported at "
                f"{block_ref}: {scrubbed_narrative}. Requesting prompt municipal housing "
                "code inspection and written violation record."
            ),
            "privacy_notice": (
                "Tenant name, phone number, and unit number are excluded from this public-log draft; "
                "provide unit access contact details only in the city portal's private callback fields."
            ),
        },
        "pre_hearing_evidence_checklist": checklist,
        "filing_and_relief_strategy": filing_strategy,
    }
