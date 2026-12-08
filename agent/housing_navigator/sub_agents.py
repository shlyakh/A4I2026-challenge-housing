"""Specialist sub-agents for Track 1 (Today at Intake), Legal Writing, and UI Formatting.

Physical separation of tools guarantees that `audit_*` demographic columns can
ONLY be accessed by `equity_audit_and_fallback_agent` strictly after triage,
never by the Track 1 intake researchers.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from google.adk.agents import LlmAgent

from agent.neighborhood_subagent import build_neighborhood_subagent
from .config import AgentConfig
from .mcp_tools import build_bigquery_mcp_toolset
from .prompts import (
    build_equity_fallback_instruction,
    build_habitability_researcher_instruction,
    build_legal_document_writer_instruction,
    build_policy_tract_researcher_instruction,
    build_ui_formatter_instruction,
)
from .schemas import NavigatorResponse
from .tools import (
    draft_311_inspection_packet,
    get_tract_displacement_context,
    match_relief_programs_and_statutes,
    run_post_output_equity_audit,
    search_habitability_complaints,
)


@dataclass(frozen=True)
class Track1SubAgents:
    """Container holding the five scoped Track 1 specialist sub-agents."""

    habitability_evidence_researcher: LlmAgent
    policy_and_tract_researcher: LlmAgent
    equity_audit_and_fallback_agent: LlmAgent
    legal_document_writer_agent: LlmAgent
    nyc_neighborhood_specialist: LlmAgent


def build_track1_sub_agents(cfg: AgentConfig) -> Track1SubAgents:
    """Instantiate the four scoped Track 1 specialist LlmAgents.

    Each BigQuery-reading researcher receives its own `McpToolset` instance so
    parallel `AgentTool` invocations never share a single MCP HTTP session.
    """
    habitability_tools: list[Any] = [search_habitability_complaints]
    hab_mcp = build_bigquery_mcp_toolset(cfg)
    if hab_mcp is not None:
        habitability_tools.append(hab_mcp)

    habitability_evidence_researcher = LlmAgent(
        name="habitability_evidence_researcher",
        model=cfg.gemini_model,
        description=(
            "Searches 100-block municipal 311 habitability complaints via BigQuery "
            "AI.EMBED + VECTOR_SEARCH, filters for active open residential cases, "
            "audits rejected DECOY-*/Commercial/Closed near-misses, and verifies "
            "311 records via read-only BigQuery MCP."
        ),
        instruction=build_habitability_researcher_instruction(cfg),
        tools=habitability_tools,
    )

    policy_tools: list[Any] = [
        match_relief_programs_and_statutes,
        get_tract_displacement_context,
    ]
    policy_mcp = build_bigquery_mcp_toolset(cfg)
    if policy_mcp is not None:
        policy_tools.append(policy_mcp)

    policy_and_tract_researcher = LlmAgent(
        name="policy_and_tract_researcher",
        model=cfg.gemini_model,
        description=(
            "Matches local emergency rental relief programs (habitability-contingent "
            "vs. general arrears) and housing statutes, pulls fan-out-safe 4-quarter "
            "[Modeled] eviction + real ACS tract context (without audit_* columns), "
            "and answers read-only BigQuery schema/table discovery questions via MCP."
        ),
        instruction=build_policy_tract_researcher_instruction(cfg),
        tools=policy_tools,
    )

    equity_audit_and_fallback_agent = LlmAgent(
        name="equity_audit_and_fallback_agent",
        model=cfg.gemini_model,
        description=(
            "Handles (1) post-output Equity Audits on already-selected census tracts "
            "using audit_* shares and no_vehicle_rate, and (2) PII-safe 311 inspection "
            "request drafts + pre-hearing photo checklists when a tenant's block has "
            "zero open 311 complaints (silent distress fallback)."
        ),
        instruction=build_equity_fallback_instruction(cfg),
        tools=[
            run_post_output_equity_audit,
            draft_311_inspection_packet,
        ],
    )

    legal_document_writer_agent = LlmAgent(
        name="legal_document_writer_agent",
        model=cfg.gemini_model,
        description=(
            "Drafts a print-ready Tenant Action Checklist Handout and Supervising "
            "Attorney Corroboration Brief from verified case facts following the "
            "Columbia Law School Writing Center's Clear and Active Legal Writing standard."
        ),
        instruction=build_legal_document_writer_instruction(cfg),
        tools=[],
    )

    nyc_neighborhood_specialist = build_neighborhood_subagent(model=cfg.gemini_model)

    return Track1SubAgents(
        habitability_evidence_researcher=habitability_evidence_researcher,
        policy_and_tract_researcher=policy_and_tract_researcher,
        equity_audit_and_fallback_agent=equity_audit_and_fallback_agent,
        legal_document_writer_agent=legal_document_writer_agent,
        nyc_neighborhood_specialist=nyc_neighborhood_specialist,
    )


def build_ui_response_formatter(cfg: AgentConfig) -> LlmAgent:
    """Create the tool-free Stage 2 formatter enforcing strict Frontend JSON output."""
    return LlmAgent(
        name="ui_response_formatter",
        model=cfg.gemini_model,
        description=(
            "Converts the coordinator's verified intake draft into strict "
            "NavigatorResponse Pydantic JSON for the Frontend UI."
        ),
        instruction=build_ui_formatter_instruction(cfg),
        output_schema=NavigatorResponse,
        output_key="ui_payload",
    )
