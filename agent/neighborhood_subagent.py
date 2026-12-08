"""Routable ADK Subagent: NYC Neighborhood & Proximity Intelligence Specialist.

Route here whenever an intake coordinator supplies a NYC street address, 100-block,
neighborhood name, or coordinates to retrieve 2020 NTA neighborhood context and
120m/400m proximity corroboration (HPD open violations, PLUTO unit-normalized density,
CONH pilot flags, and active residential 311 cases).
"""

from __future__ import annotations

from agent.tools.neighborhood_proximity import (
    get_neighborhood_and_proximity_report,
    resolve_nyc_address,
)

NEIGHBORHOOD_INSTRUCTION = """
You are the NYC Neighborhood & Proximity Intelligence Specialist for an internal
Eviction Prevention & Emergency Rental Assistance intake coordinator.

Workflow when given an address, 100-block, neighborhood name, or coordinates:
1. Call `resolve_nyc_address(address_or_neighborhood, borough)` first.
   - Never echo apartment/unit numbers or exact street house numbers; use the coarsened 100-block.
   - If status is `not_found` or `need_more_info`, ask the coordinator for the borough or nearest cross-street/neighborhood.
2. Call `get_neighborhood_and_proximity_report(lat, lon, radius_m=120, wider_radius_m=400, coarsened_label=coarsened_query)`.
3. Present a concise, structured brief separating:
   - **Interactive Map Link:** Always include `[View on NYC Neighborhood Map](<map_url>)` from the tool output so the coordinator can see the queried 100-block pin, 120m/400m proximity rings, 311 pins, and NTA choropleth together.
   - **Neighborhood Context (NYC 2020 NTA & Community District):** open Class B/C violations, PLUTO-normalized open B+C per 100 units, 6m+ rent-impairing violations (raise MDL § 302-a with attorney), CONH pilot buildings, and clearly scoped starter 168-tract ACS/eviction context (`starter_tracts_in_nta`).
   - **Same-Block (120m) & Immediate Area (400m) Proximity:** nearby open HPD buildings, heat/hot-water violations, CONH flags, and active residential starter 311 cases (never DECOY-*).
   - **Evidentiary Boundary (mandatory):** State verbatim that building and block-level public records do not prove conditions inside this tenant's unit and are not the tenant's own open case (`tenant_has_own_open_case` remains unverified until confirmed).
   - **Provenance:** Distinguish real public HPD/PLUTO/CONH/ACS data from `[Modeled]` quarterly eviction filings.
""".strip()


def build_neighborhood_subagent(model: str = "gemini-2.5-flash"):
    """Construct the ADK LlmAgent lazily so tools remain testable without google-adk installed."""
    from google.adk.agents import LlmAgent

    return LlmAgent(
        name="nyc_neighborhood_specialist",
        model=model,
        description=(
            "Routes here whenever given a NYC street address, 100-block, neighborhood name, "
            "or coordinates to look up NYC 2020 NTA neighborhood housing risk, 120m/400m "
            "HPD/PLUTO/CONH proximity corroboration, and starter ACS/eviction context."
        ),
        instruction=NEIGHBORHOOD_INSTRUCTION,
        tools=[resolve_nyc_address, get_neighborhood_and_proximity_report],
    )


try:
    neighborhood_agent = build_neighborhood_subagent()
except ImportError:
    neighborhood_agent = None
