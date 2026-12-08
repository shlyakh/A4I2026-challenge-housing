"""Google-managed BigQuery MCP server integration for the ADK agent."""

from __future__ import annotations

import logging
from typing import Any

from .config import AgentConfig

logger = logging.getLogger(__name__)


def build_bigquery_mcp_toolset(cfg: AgentConfig) -> Any | None:
    """Create an ADK McpToolset connected to BigQuery's managed MCP server.

    Supports both Google's managed BigQuery MCP endpoint
    (``https://bigquery.googleapis.com/mcp``) and a Cloud Run deployment of
    MCP Toolbox for Databases via ``BIGQUERY_MCP_URL``.

    Returns ``None`` if ``ENABLE_BIGQUERY_MCP=false`` or if ADC credentials
    cannot be initialized yet during local scaffolding.
    """
    if not cfg.enable_bigquery_mcp:
        logger.info("BigQuery MCP toolset disabled via ENABLE_BIGQUERY_MCP=false.")
        return None

    try:
        import google.auth
        from google.auth.transport.requests import Request
        from google.adk.tools.mcp_tool import McpToolset
        from google.adk.tools.mcp_tool.mcp_session_manager import (
            StreamableHTTPConnectionParams,
        )
    except ImportError as exc:
        logger.warning("Could not import ADK MCP dependencies: %s", exc)
        return None

    credentials = None
    detected_project = cfg.project_id
    auth_request = Request()

    try:
        credentials, default_project = google.auth.default(
            scopes=["https://www.googleapis.com/auth/bigquery"]
        )
        if not detected_project and default_project:
            detected_project = default_project
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Application Default Credentials unavailable for BigQuery MCP (%s). "
            "Run `gcloud auth application-default login` to enable MCP tools.",
            exc,
        )
        return None

    def _adc_header_provider(_context: Any = None) -> dict[str, str]:
        if not credentials.valid or not credentials.token:
            credentials.refresh(auth_request)
        headers: dict[str, str] = {"Authorization": f"Bearer {credentials.token}"}
        if detected_project:
            headers["x-goog-user-project"] = detected_project
        return headers

    toolset_kwargs: dict[str, Any] = {
        "connection_params": StreamableHTTPConnectionParams(
            url=cfg.bigquery_mcp_url,
            timeout=15.0,
            sse_read_timeout=120.0,
        ),
        "header_provider": _adc_header_provider,
    }
    if cfg.bigquery_mcp_tool_filter:
        toolset_kwargs["tool_filter"] = list(cfg.bigquery_mcp_tool_filter)

    return McpToolset(**toolset_kwargs)
