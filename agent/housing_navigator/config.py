"""Configuration helpers for the Housing Stability Navigator ADK agent."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class AgentConfig:
    """Runtime settings loaded from environment variables."""

    project_id: str
    dataset: str
    bq_location: str
    vertex_location: str
    vertex_connection: str
    embedding_model: str
    gemini_model: str
    metro_area: str
    enable_bigquery_mcp: bool
    bigquery_mcp_url: str
    bigquery_mcp_tool_filter: tuple[str, ...]

    @property
    def fq_dataset(self) -> str:
        if not self.project_id:
            raise ValueError(
                "GOOGLE_CLOUD_PROJECT is not set. Export GOOGLE_CLOUD_PROJECT or set it in agent/.env."
            )
        return f"{self.project_id}.{self.dataset}"


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_csv(value: str | None) -> tuple[str, ...]:
    if not value:
        return ()
    return tuple(item.strip() for item in value.split(",") if item.strip())


def load_config() -> AgentConfig:
    """Load configuration from environment variables with challenge defaults."""
    project_id = (
        os.getenv("GOOGLE_CLOUD_PROJECT")
        or os.getenv("GCLOUD_PROJECT")
        or os.getenv("BQ_PROJECT_ID")
        or ""
    ).strip()

    return AgentConfig(
        project_id=project_id,
        dataset=os.getenv("A4I_DATASET", "a4i_housing").strip(),
        bq_location=os.getenv("A4I_LOCATION", "US").strip(),
        vertex_location=os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1").strip(),
        vertex_connection=os.getenv("A4I_VERTEX_CONNECTION", "us.a4i-vertex").strip(),
        embedding_model=os.getenv("A4I_EMBEDDING_MODEL", "gemini-embedding-2").strip(),
        gemini_model=os.getenv("GOOGLE_GENAI_MODEL", "gemini-2.5-flash").strip(),
        metro_area=os.getenv("A4I_METRO", "San Francisco").strip(),
        enable_bigquery_mcp=_parse_bool(os.getenv("ENABLE_BIGQUERY_MCP"), default=True),
        bigquery_mcp_url=os.getenv(
            "BIGQUERY_MCP_URL", "https://bigquery.googleapis.com/mcp"
        ).strip(),
        bigquery_mcp_tool_filter=_parse_csv(os.getenv("BIGQUERY_MCP_TOOL_FILTER")),
    )
