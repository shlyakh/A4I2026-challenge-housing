"""ADK root_agent entrypoint for the Housing Stability & Eviction Prevention Navigator."""

from __future__ import annotations

from typing import Any

from dotenv import load_dotenv
from google.adk.agents import LlmAgent

from .config import load_config
from .mcp_tools import build_bigquery_mcp_toolset
from .prompts import build_system_instruction
from .tools import (
    get_tract_displacement_context,
    match_relief_programs_and_statutes,
    run_post_output_equity_audit,
    search_habitability_complaints,
)

# Load local agent/.env if present (safe no-op in Cloud Run / Agent Runtime).
load_dotenv()

_cfg = load_config()

_tools: list[Any] = [
    search_habitability_complaints,
    match_relief_programs_and_statutes,
    get_tract_displacement_context,
    run_post_output_equity_audit,
]

_bq_mcp_toolset = build_bigquery_mcp_toolset(_cfg)
if _bq_mcp_toolset is not None:
    _tools.append(_bq_mcp_toolset)

root_agent = LlmAgent(
    name="housing_stability_navigator",
    model=_cfg.gemini_model,
    description=(
        "Internal legal-aid and municipal eviction-prevention navigator combining "
        "BigQuery Vector Search over 100-block 311 habitability narratives, "
        "relational eligibility filtering, housing statutes, emergency relief "
        "programs, and fan-out-safe neighborhood displacement context."
    ),
    instruction=build_system_instruction(_cfg),
    tools=_tools,
)
