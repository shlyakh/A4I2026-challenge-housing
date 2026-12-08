"""ADK root_agent entrypoint for the Housing Stability & Eviction Prevention Navigator.

Architecture (Track 1 — Extensible to Track 2):
- One Root Coordinator (`housing_stability_navigator`) owns the coordinator
  conversation and synthesizes the final Tenant Stabilization Brief.
- Three specialist sub-agents are invoked via `AgentTool` so the root agent
  retains control across multi-step research and enforces physical isolation
  of `audit_*` demographic columns.
- Phase 2 (Track 2 — Relief Cycle Allocator) plugs cleanly into `_root_tools`
  below as one additional `AgentTool` with zero refactoring of Track 1.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from google.adk.agents import LlmAgent
from google.adk.tools.agent_tool import AgentTool

from .config import load_config
from .prompts import build_root_instruction
from .sub_agents import build_track1_sub_agents

# Load .env from agent/.env and housing_navigator/.env if present (safe no-op on Cloud Run).
_PKG_DIR = Path(__file__).resolve().parent
load_dotenv(_PKG_DIR.parent / ".env")
load_dotenv(_PKG_DIR / ".env")

_cfg = load_config()
# Ensure google-genai Vertex AI client picks up the configured global location.
os.environ.setdefault("GOOGLE_CLOUD_LOCATION", _cfg.vertex_location)

sub_agents = build_track1_sub_agents(_cfg)

_root_tools: list[Any] = [
    AgentTool(agent=sub_agents.habitability_evidence_researcher),
    AgentTool(agent=sub_agents.policy_and_tract_researcher),
    AgentTool(agent=sub_agents.equity_audit_and_fallback_agent),
    # Phase 2 (Track 2) plug-in slot:
    # AgentTool(agent=relief_cycle_allocator_agent),
]

root_agent = LlmAgent(
    name="housing_stability_navigator",
    model=_cfg.gemini_model,
    description=(
        "Internal legal-aid and municipal eviction-prevention coordinator "
        "(Track 1: Today at Intake) orchestrating semantic BigQuery Vector Search "
        "over 100-block 311 narratives, decoy auditing, statutory & relief-fund "
        "matching, fan-out-safe tract context, and isolated post-output Equity Audits."
    ),
    instruction=build_root_instruction(_cfg),
    tools=_root_tools,
)
