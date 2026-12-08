"""ADK root_agent entrypoint for the Housing Stability & Eviction Prevention Navigator.

Architecture (Track 1 — Option A: SequentialAgent + Strict Frontend JSON):
1. `intake_coordinator` (LlmAgent): Interactive 3-stage coordinator (clarify ->
   summary-first triage -> on-demand Columbia Law printable legal checklist)
   orchestrating four specialist sub-agents via `AgentTool`. Writes verified
   findings into `session.state["coordinator_draft"]`.
2. `ui_response_formatter` (LlmAgent, tool-free): Reads `{coordinator_draft}`
   and emits strict `NavigatorResponse` Pydantic JSON (saved to
   `session.state["ui_payload"]`) on every turn so tools and `output_schema`
   never conflict.

Phase 2 (Track 2 — Relief Cycle Allocator) plugs cleanly into
`_coordinator_tools` below as one additional `AgentTool` with zero refactoring.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from google.adk.agents import LlmAgent, SequentialAgent
from google.adk.tools.agent_tool import AgentTool

from .config import load_config
from .prompts import build_coordinator_instruction
from .sub_agents import build_track1_sub_agents, build_ui_response_formatter

# Load .env from agent/.env and housing_navigator/.env if present (safe no-op on Cloud Run).
_PKG_DIR = Path(__file__).resolve().parent
load_dotenv(_PKG_DIR.parent / ".env")
load_dotenv(_PKG_DIR / ".env")

_cfg = load_config()
# Ensure google-genai Vertex AI client picks up the configured global location.
os.environ.setdefault("GOOGLE_CLOUD_LOCATION", _cfg.vertex_location)

sub_agents = build_track1_sub_agents(_cfg)

_coordinator_tools: list[Any] = [
    AgentTool(agent=sub_agents.habitability_evidence_researcher),
    AgentTool(agent=sub_agents.policy_and_tract_researcher),
    AgentTool(agent=sub_agents.equity_audit_and_fallback_agent),
    AgentTool(agent=sub_agents.legal_document_writer_agent),
    AgentTool(agent=sub_agents.nyc_neighborhood_specialist),
    # Phase 2 (Track 2) plug-in slot:
    # AgentTool(agent=relief_cycle_allocator_agent),
]

intake_coordinator = LlmAgent(
    name="intake_coordinator",
    model=_cfg.gemini_model,
    description=(
        "Interactive Track 1 legal-aid coordinator that asks concise clarifying "
        "questions when context is missing, orchestrates BigQuery Vector Search "
        "and policy/tract researchers, and delegates printable legal handouts to "
        "the Columbia Law legal document writer."
    ),
    instruction=build_coordinator_instruction(_cfg),
    tools=_coordinator_tools,
    output_key="coordinator_draft",
)

ui_response_formatter = build_ui_response_formatter(_cfg)

root_agent = SequentialAgent(
    name="housing_stability_navigator",
    description=(
        "Two-stage Track 1 Housing Stability & Eviction Prevention Navigator: "
        "interactive multi-agent research coordinator followed by a strict "
        "NavigatorResponse Pydantic JSON formatter for the Frontend UI."
    ),
    sub_agents=[intake_coordinator, ui_response_formatter],
)
