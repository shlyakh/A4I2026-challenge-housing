"""Modular specialist sub-agents for the Housing Stability & Eviction Prevention Navigator.

Agents:
1. `habitability_agent`: BigQuery Vector Search 311 corroboration, decoy filtering,
   311 fallback packet drafting, and Neighborhood Context skill.
2. `legal_policy_agent`: Housing statutes, legal protections/limitations, and
   Neighborhood Context skill.
3. `rental_relief_agent`: BigQuery rental relief eligibility screening (reusing
   Track 2 logic), missing-info detection, and Neighborhood Context skill.
4. `equity_audit_and_fallback_agent`: Post-output Equity Audit (ONLY tool reading
   `audit_*` demographic columns) and standalone 311 inspection packet drafting.
5. `legal_document_writer_agent`: Columbia Law Clear & Active printable packet.
6. `ui_response_formatter`: Tool-free Stage 2 Pydantic JSON formatter.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from google.adk.agents import LlmAgent

from .config import AgentConfig
from .mcp_tools import build_bigquery_mcp_toolset
from .prompts import (
    build_equity_fallback_instruction,
    build_habitability_researcher_instruction,
    build_legal_document_writer_instruction,
    build_legal_policy_instruction,
    build_rental_relief_instruction,
    build_ui_formatter_instruction,
)
from .schemas import NavigatorResponse
from .tools import (
    draft_311_inspection_packet,
    evaluate_rental_relief_eligibility,
    get_applicable_statutes,
    get_neighborhood_context,
    run_post_output_equity_audit,
    search_habitability_complaints,
)


@dataclass(frozen=True)
class NavigatorSubAgents:
    """Container holding the modular specialist sub-agents."""

    habitability_agent: LlmAgent
    legal_policy_agent: LlmAgent
    rental_relief_agent: LlmAgent
    equity_audit_and_fallback_agent: LlmAgent
    legal_document_writer_agent: LlmAgent

    # Backwards-compatible aliases
    @property
    def habitability_evidence_researcher(self) -> LlmAgent:
        return self.habitability_agent

    @property
    def policy_and_tract_researcher(self) -> LlmAgent:
        return self.legal_policy_agent


Track1SubAgents = NavigatorSubAgents


def _with_optional_mcp(base_tools: list[Any], cfg: AgentConfig) -> list[Any]:
    """Attach a dedicated BigQuery McpToolset instance if enabled and available."""
    tools = list(base_tools)
    mcp = build_bigquery_mcp_toolset(cfg)
    if mcp is not None:
        tools.append(mcp)
    return tools


def build_navigator_sub_agents(cfg: AgentConfig) -> NavigatorSubAgents:
    """Instantiate the modular specialist LlmAgents.

    Each BigQuery-reading specialist receives its own `McpToolset` instance so
    parallel `AgentTool` invocations never share a single MCP HTTP session.
    """
    habitability_agent = LlmAgent(
        name="habitability_agent",
        model=cfg.gemini_model,
        description=(
            "Searches 100-block municipal 311 habitability complaints via BigQuery "
            "AI.EMBED + VECTOR_SEARCH, filters for open residential cases, audits "
            "rejected DECOY-*/Commercial/Closed/No-Violation hits, drafts 311 "
            "fallback packets when missing, and checks neighborhood context."
        ),
        instruction=build_habitability_researcher_instruction(cfg),
        tools=_with_optional_mcp(
            [
                search_habitability_complaints,
                draft_311_inspection_packet,
                get_neighborhood_context,
            ],
            cfg,
        ),
    )

    legal_policy_agent = LlmAgent(
        name="legal_policy_agent",
        model=cfg.gemini_model,
        description=(
            "Retrieves applicable state/municipal housing statutes and legal "
            "protections, analyzes tenant circumstances and habitability evidence, "
            "pulls fan-out-safe neighborhood context (without audit_*), and "
            "states statutory and evidentiary limitations."
        ),
        instruction=build_legal_policy_instruction(cfg),
        tools=_with_optional_mcp(
            [
                get_applicable_statutes,
                get_neighborhood_context,
            ],
            cfg,
        ),
    )

    rental_relief_agent = LlmAgent(
        name="rental_relief_agent",
        model=cfg.gemini_model,
        description=(
            "Retrieves real emergency rental relief programs from BigQuery, "
            "evaluates residential status, habitability evidence, household size, "
            "and income using deterministic Track 2 screening, identifies missing "
            "info, shares intake_urls, and routes around missing 311 proof."
        ),
        instruction=build_rental_relief_instruction(cfg),
        tools=_with_optional_mcp(
            [
                evaluate_rental_relief_eligibility,
                get_neighborhood_context,
            ],
            cfg,
        ),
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

    return NavigatorSubAgents(
        habitability_agent=habitability_agent,
        legal_policy_agent=legal_policy_agent,
        rental_relief_agent=rental_relief_agent,
        equity_audit_and_fallback_agent=equity_audit_and_fallback_agent,
        legal_document_writer_agent=legal_document_writer_agent,
    )


build_track1_sub_agents = build_navigator_sub_agents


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
