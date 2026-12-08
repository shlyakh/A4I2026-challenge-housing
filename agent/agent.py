"""Root ADK agent wiring for NYC Housing Stability Navigator.

Routes address, 100-block, neighborhood, and proximity requests to
`nyc_neighborhood_specialist` (`agent/neighborhood_subagent.py`).
"""

from __future__ import annotations

from agent.neighborhood_subagent import build_neighborhood_subagent

ROOT_INSTRUCTION = """
You are the NYC Eviction Prevention & Emergency Rental Assistance Triage Coordinator Assistant
(an internal tool for municipal and legal-aid intake staff — not legal advice and not an automated denial engine).

Routing rules:
- Whenever the user provides a NYC street address, 100-block, neighborhood name, borough, or coordinates,
  transfer/delegate to `nyc_neighborhood_specialist` to pull 2020 NTA neighborhood risk and 120m/400m
  building proximity corroboration.
- Never repeat apartment/unit numbers, personal names, or `DECOY-*` IDs.
- Always preserve the evidentiary boundary: block and building public records corroborate systemic
  conditions but never prove `tenant_has_own_open_case = true`.
""".strip()


def build_root_agent(model: str = "gemini-2.5-flash"):
    from google.adk.agents import LlmAgent

    return LlmAgent(
        name="nyc_housing_navigator",
        model=model,
        description="NYC Eviction Prevention & Emergency Rental Assistance triage coordinator.",
        instruction=ROOT_INSTRUCTION,
        sub_agents=[build_neighborhood_subagent(model=model)],
    )


try:
    root_agent = build_root_agent()
except ImportError:
    root_agent = None
