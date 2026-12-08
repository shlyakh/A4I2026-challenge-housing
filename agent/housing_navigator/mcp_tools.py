"""Google-managed BigQuery MCP server integration for the ADK agent."""

from __future__ import annotations

import logging
from typing import Any

from .config import AgentConfig

BIGQUERY_MCP_URL = "https://bigquery.googleapis.com/mcp"

# Default read-only tool allowlist for Google's managed BigQuery MCP server.
DEFAULT_BIGQUERY_MCP_TOOLS: tuple[str, ...] = (
    "list_dataset_ids",
    "list_table_ids",
    "get_dataset_info",
    "get_table_info",
    "execute_sql_readonly",
)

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
        from google.adk.tools.mcp_tool.mcp_toolset import McpToolset
        from google.adk.tools.mcp_tool.mcp_session_manager import (
            StreamableHTTPConnectionParams,
        )
    except ImportError as exc:
        logger.warning("Could not import ADK MCP dependencies: %s", exc)
        return None

    project_id = cfg.project_id
    auth_request = Request()

    try:
        credentials, default_project = google.auth.default(
            scopes=["https://www.googleapis.com/auth/bigquery"]
        )
        if not project_id and default_project:
            project_id = default_project
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Application Default Credentials unavailable for BigQuery MCP (%s). "
            "Run `gcloud auth application-default login` to enable MCP tools.",
            exc,
        )
        return None

    def _auth_headers(_context: Any = None) -> dict[str, str]:
        if not credentials.valid or not credentials.token:
            credentials.refresh(auth_request)
        headers: dict[str, str] = {"Authorization": f"Bearer {credentials.token}"}
        if project_id:
            headers["x-goog-user-project"] = project_id
        return headers

    mcp_url = cfg.bigquery_mcp_url or BIGQUERY_MCP_URL
    toolset_kwargs: dict[str, Any] = {
        "connection_params": StreamableHTTPConnectionParams(
            url=mcp_url,
            timeout=15.0,
            sse_read_timeout=120.0,
        ),
        "header_provider": _auth_headers,
    }

    if cfg.bigquery_mcp_tool_filter == ("*",):
        pass
    elif cfg.bigquery_mcp_tool_filter:
        toolset_kwargs["tool_filter"] = list(cfg.bigquery_mcp_tool_filter)
    else:
        toolset_kwargs["tool_filter"] = list(DEFAULT_BIGQUERY_MCP_TOOLS)

    return McpToolset(**toolset_kwargs)
