"""Local stdio MCP server/proxy for any stdio-capable AI harness.

Modes:
1. Hermes Webapp / Hub Proxy mode (default when CORTEX_HUB_URL is set and CORTEX_DIRECT_LOCAL != 1):
   Forwards MCP tool calls over HTTP to Hermes Webapp (`/api/plugins/hermes-cortex`) or standalone Hub (`/api/v1`).
2. Direct Local mode (no background server — set CORTEX_DIRECT_LOCAL=1 or unset CORTEX_HUB_URL):
   Reads/writes directly to the local Markdown+Git vault and SQLite FTS5 index on disk.
"""
from __future__ import annotations

import os
from typing import Any
from urllib.parse import urlparse

import httpx
from mcp.server.mcpserver import MCPServer

from hermes_cortex.config import CortexSettings
from hermes_cortex.server import build_mcp_server
from hermes_cortex.service import CortexService


def resolve_api_base(hub_url: str) -> str:
    """Resolve the REST API base URL from either a Hermes Webapp URL or a standalone Hub URL."""
    base = hub_url.strip().rstrip("/")
    if not base:
        return ""
    if base.endswith("/api/plugins/hermes-cortex") or base.endswith("/api/v1"):
        return base
    parsed = urlparse(base)
    if parsed.port == 30474:
        return f"{base}/api/v1"
    return f"{base}/api/plugins/hermes-cortex"


def build_auth_headers(auth_token: str) -> dict[str, str]:
    tok = auth_token.strip()
    if not tok:
        return {}
    return {
        "Authorization": f"Bearer {tok}",
        "X-Hermes-Session-Token": tok,
    }


def build_stdio_proxy(hub_url: str, auth_token: str = "", default_source: str = "omarchy:external") -> MCPServer:
    api_base = resolve_api_base(hub_url)
    headers = build_auth_headers(auth_token)

    def _call(method: str, path: str, *, params: dict | None = None, json_body: dict | None = None) -> dict[str, Any]:
        with httpx.Client(timeout=httpx.Timeout(15.0, connect=4.0), trust_env=False) as client:
            r = client.request(method, f"{api_base}{path}", headers=headers, params=params, json=json_body)
            r.raise_for_status()
            return r.json()

    mcp = MCPServer(
        name="hermes-cortex",
        instructions=(
            "Shared bidirectional memory between Hermes Agent and external AI tools. "
            "Query before starting project work and record key decisions/handoffs when done."
        ),
    )

    @mcp.tool()
    def memory_search(
        query: str,
        project: str = "",
        kind: str = "",
        source_prefix: str = "",
        exclude_source_prefix: str = "",
        limit: int = 8,
    ) -> dict[str, Any]:
        """Search shared memories across Hermes Agent and external AI tools."""
        body = {
            "query": query,
            "project": project or None,
            "kind": kind or None,
            "source_prefix": source_prefix or None,
            "exclude_source_prefix": exclude_source_prefix or None,
            "limit": limit,
        }
        return _call("POST", "/search", json_body=body)

    @mcp.tool()
    def memory_save(
        title: str,
        content: str,
        kind: str = "fact",
        project: str = "global",
        source: str = "",
        tags: list[str] | None = None,
        importance: int = 3,
        supersedes: str = "",
    ) -> dict[str, Any]:
        """Save a verified fact, decision, preference, or procedure into Hermes Cortex."""
        body = {
            "title": title,
            "content": content,
            "kind": kind,
            "project": project,
            "source": source or default_source,
            "tags": tags or [],
            "importance": importance,
            "supersedes": supersedes or None,
        }
        return _call("POST", "/memories", json_body=body)

    @mcp.tool()
    def memory_handoff(
        project: str,
        summary: str,
        from_agent: str = "",
        to_agent: str = "hermes:default",
        completed: list[str] | None = None,
        next_steps: list[str] | None = None,
        blockers: list[str] | None = None,
        files_touched: list[str] | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        """Create a structured cross-agent handoff back to Hermes Agent (or another AI tool)."""
        body = {
            "project": project,
            "from_agent": from_agent or default_source,
            "to_agent": to_agent,
            "summary": summary,
            "completed": completed or [],
            "next_steps": next_steps or [],
            "blockers": blockers or [],
            "files_touched": files_touched or [],
            "tags": tags or [],
        }
        return _call("POST", "/handoffs", json_body=body)

    @mcp.tool()
    def memory_recent(
        project: str = "",
        kind: str = "",
        source_prefix: str = "",
        exclude_source_prefix: str = "",
        limit: int = 12,
    ) -> dict[str, Any]:
        """Fetch recent memories/handoffs from Hermes Cortex."""
        params: dict[str, Any] = {"limit": limit}
        if project:
            params["project"] = project
        if kind:
            params["kind"] = kind
        if source_prefix:
            params["source_prefix"] = source_prefix
        if exclude_source_prefix:
            params["exclude_source_prefix"] = exclude_source_prefix
        return _call("GET", "/memories", params=params)

    @mcp.tool()
    def memory_get(memory_id: str) -> dict[str, Any]:
        """Fetch a single memory by ID."""
        return _call("GET", f"/memories/{memory_id}")

    @mcp.tool()
    def memory_stats() -> dict[str, Any]:
        """Get Cortex stats (active memories, sources, projects)."""
        return _call("GET", "/stats")

    return mcp


def run_stdio_proxy() -> None:
    direct_local = os.environ.get("CORTEX_DIRECT_LOCAL", "").strip().lower() in ("1", "true", "yes")
    hub_url = os.environ.get("CORTEX_HUB_URL", "").strip()
    if direct_local or not hub_url:
        svc = CortexService(CortexSettings.from_env())
        try:
            build_mcp_server(svc).run(transport="stdio")
        finally:
            svc.close()
        return
    token = os.environ.get("CORTEX_AUTH_TOKEN", "")
    source = os.environ.get("CORTEX_SOURCE", "omarchy:external")
    build_stdio_proxy(hub_url, token, source).run(transport="stdio")
