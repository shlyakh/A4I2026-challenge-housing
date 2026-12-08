"""ADK root_agent entrypoint for the Housing Stability & Eviction Prevention Navigator.

Architecture (Modular Multi-Agent Pipeline + Strict Frontend JSON):
1. `intake_coordinator` (LlmAgent): Understands user intent, conditionally
   invokes specialist agents (`habitability_agent`, `legal_policy_agent`,
   `rental_relief_agent`, `equity_audit_and_fallback_agent`, and
   `legal_document_writer_agent`) via `AgentTool`, manages dependencies and
   multi-turn context, and writes verified findings into
   `session.state["coordinator_draft"]`.
2. `ui_response_formatter` (LlmAgent, tool-free): Reads `{coordinator_draft}`
   and emits strict `NavigatorResponse` Pydantic JSON (saved to
   `session.state["ui_payload"]`) on every turn so tools and `output_schema`
   never conflict.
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
from .sub_agents import build_navigator_sub_agents, build_ui_response_formatter
from .tools import get_neighborhood_context

# Load .env from agent/.env and housing_navigator/.env if present (safe no-op on Cloud Run).
_PKG_DIR = Path(__file__).resolve().parent
load_dotenv(_PKG_DIR.parent / ".env")
load_dotenv(_PKG_DIR / ".env")

_cfg = load_config()
# Ensure google-genai Vertex AI client picks up the configured global location.
os.environ.setdefault("GOOGLE_CLOUD_LOCATION", _cfg.vertex_location)

sub_agents = build_navigator_sub_agents(_cfg)

_coordinator_tools: list[Any] = [
    AgentTool(agent=sub_agents.habitability_agent),
    AgentTool(agent=sub_agents.legal_policy_agent),
    AgentTool(agent=sub_agents.rental_relief_agent),
    AgentTool(agent=sub_agents.equity_audit_and_fallback_agent),
    AgentTool(agent=sub_agents.legal_document_writer_agent),
    get_neighborhood_context,
]

intake_coordinator = LlmAgent(
    name="intake_coordinator",
    model=_cfg.gemini_model,
    description=(
        "Interactive Coordinator Agent that routes housing, legal policy, rental "
        "relief, equity audit, and printable brief requests to specialized agents "
        "and consolidates verified findings for the UI formatter."
    ),
    instruction=build_coordinator_instruction(_cfg),
    tools=_coordinator_tools,
    output_key="coordinator_draft",
)

ui_response_formatter = build_ui_response_formatter(_cfg)

root_agent = SequentialAgent(
    name="housing_stability_navigator",
    description=(
        "Two-stage Housing Stability & Eviction Prevention Navigator: "
        "modular multi-agent coordinator followed by a strict "
        "NavigatorResponse Pydantic JSON formatter for the Frontend UI."
    ),
    sub_agents=[intake_coordinator, ui_response_formatter],
)
