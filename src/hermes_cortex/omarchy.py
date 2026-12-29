"""Universal Omarchy AI harness discovery & MCP connector (no hardcoded LLM list!).

Philosophy:
- Never restrict to a fixed list of LLMs or models.
- Dynamically discover installed AI harnesses on Omarchy (CLI, IDE, desktop, agent frameworks)
  by probing standard XDG/home config conventions and PATH.
- Inject the universal Cortex protocol into Omarchy's shared ~/.agents/AGENTS.md (which Omarchy
  symlinks automatically across Claude Code, Codex, Antigravity, OpenCode, Pi, etc.).
- Register MCP configs cleanly for any discovered MCP-capable harness and emit universal
  HTTP + stdio snippets for any future/custom harness.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
from typing import Any

MARKER_START = "<!-- hermes-cortex:start -->"
MARKER_END = "<!-- hermes-cortex:end -->"


@dataclass(slots=True)
class HarnessTarget:
    id: str
    name: str
    detected: bool
    config_path: Path | None
    config_format: str  # "json-mcpServers" | "toml-codex" | "opencode-json" | "generic"
    reason: str


def discover_harnesses(home: Path | None = None) -> list[HarnessTarget]:
    """Dynamically detect AI agent harnesses present on this Omarchy / Linux machine."""
    h = (home or Path.home()).resolve()
    targets: list[HarnessTarget] = []

    # 1. Google Antigravity CLI / App & Gemini CLI
    ag_candidates = [
        h / ".gemini" / "config" / "mcp_config.json",
        h / ".gemini" / "antigravity" / "mcp_config.json",
        h / ".gemini" / "antigravity-cli" / "mcp_config.json",
        h / ".gemini" / "settings.json",
    ]
    ag_dir_exists = (
        (h / ".gemini" / "config").exists()
        or (h / ".gemini" / "antigravity-cli").exists()
        or (h / ".gemini" / "antigravity").exists()
        or bool(shutil.which("agy"))
    )
    ag_cfg = next((p for p in ag_candidates if p.exists()), h / ".gemini" / "config" / "mcp_config.json")
    targets.append(
        HarnessTarget(
            id="antigravity",
            name="Google Antigravity / Gemini CLI",
            detected=ag_dir_exists or (h / ".gemini").exists(),
            config_path=ag_cfg,
            config_format="json-mcpServers",
            reason="detected ~/.gemini" if (h / ".gemini").exists() else "not installed",
        )
    )

    # 2. Claude Code (~/.claude.json or ~/.claude/settings.json)
    claude_detected = (h / ".claude").exists() or bool(shutil.which("claude"))
    claude_cfg = h / ".claude.json" if (h / ".claude.json").exists() else (h / ".claude" / "mcp.json")
    targets.append(
        HarnessTarget(
            id="claude-code",
            name="Claude Code",
            detected=claude_detected,
            config_path=claude_cfg,
            config_format="json-mcpServers",
            reason="detected ~/.claude" if claude_detected else "not installed",
        )
    )

    # 3. OpenAI Codex CLI (~/.codex/config.toml)
    codex_detected = (h / ".codex").exists() or bool(shutil.which("codex"))
    targets.append(
        HarnessTarget(
            id="codex",
            name="OpenAI Codex CLI",
            detected=codex_detected,
            config_path=h / ".codex" / "config.toml",
            config_format="toml-codex",
            reason="detected ~/.codex" if codex_detected else "not installed",
        )
    )

    # 4. OpenCode (~/.config/opencode/opencode.json)
    oc_dir = h / ".config" / "opencode"
    oc_detected = oc_dir.exists() or bool(shutil.which("opencode"))
    targets.append(
        HarnessTarget(
            id="opencode",
            name="OpenCode",
            detected=oc_detected,
            config_path=oc_dir / "opencode.json",
            config_format="opencode-json",
            reason="detected opencode" if oc_detected else "not installed",
        )
    )

    # 5. Cursor (~/.cursor/mcp.json)
    cur_detected = (h / ".cursor").exists() or bool(shutil.which("cursor"))
    targets.append(
        HarnessTarget(
            id="cursor",
            name="Cursor",
            detected=cur_detected,
            config_path=h / ".cursor" / "mcp.json",
            config_format="json-mcpServers",
            reason="detected ~/.cursor" if cur_detected else "not installed",
        )
    )

    # 6. Zed (~/.config/zed/settings.json)
    zed_detected = (h / ".config" / "zed").exists() or bool(shutil.which("zed")) or bool(shutil.which("zeditor"))
    targets.append(
        HarnessTarget(
            id="zed",
            name="Zed Editor",
            detected=zed_detected,
            config_path=h / ".config" / "zed" / "settings.json",
            config_format="generic",
            reason="detected zed" if zed_detected else "not installed",
        )
    )

    # 7. Pi / other Omarchy agents sharing ~/.agents/
    pi_detected = (h / ".pi").exists() or bool(shutil.which("pi"))
    targets.append(
        HarnessTarget(
            id="pi",
            name="Pi Agent",
            detected=pi_detected,
            config_path=h / ".pi" / "mcp.json",
            config_format="json-mcpServers",
            reason="detected pi" if pi_detected else "not installed",
        )
    )

    return targets


def build_agents_md_block(hub_url: str) -> str:
    """Concise, harness-agnostic memory protocol block for Omarchy's ~/.agents/AGENTS.md."""
    return f"""{MARKER_START}
## Shared Memory — Hermes Cortex (`{hub_url}`)

You share a bidirectional memory & handoff hub (**Hermes Cortex**) with **Hermes Agent** and every other AI tool configured on this system.

- **Before starting non-trivial project work:** call `memory_search` or `memory_recent` (via the `hermes-cortex` MCP server, or `hermes-cortex search "<query>"`) to load context, decisions, and handoffs produced by Hermes or other tools.
- **When finishing meaningful work, architectural decisions, bug fixes, or switching back to Hermes:** call `memory_save` or `memory_handoff` with a concise summary, decisions made, files touched, and next steps (tagged with `project` and `source: omarchy:<your-harness>`).
- **Never store secrets, tokens, or passwords** in shared memory.
{MARKER_END}"""


def sync_omarchy_agents_md(hub_url: str, *, home: Path | None = None) -> Path:
    """Idempotently install/update the Cortex section in Omarchy's shared ~/.agents/AGENTS.md."""
    h = (home or Path.home()).resolve()
    agents_md = h / ".agents" / "AGENTS.md"
    agents_md.parent.mkdir(parents=True, exist_ok=True)
    block = build_agents_md_block(hub_url)
    existing = agents_md.read_text(encoding="utf-8") if agents_md.exists() else ""
    pattern = re.compile(rf"{re.escape(MARKER_START)}[\s\S]*?{re.escape(MARKER_END)}")
    if pattern.search(existing):
        updated = pattern.sub(block, existing)
    else:
        sep = "\n\n" if existing.strip() else ""
        updated = existing.rstrip() + sep + block + "\n"
    tmp = agents_md.with_suffix(".md.tmp")
    tmp.write_text(updated, encoding="utf-8")
    os.replace(tmp, agents_md)
    return agents_md


def _write_json_mcp_entry(path: Path, entry: dict[str, Any], root_key: str = "mcpServers") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data: dict[str, Any] = {}
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except json.JSONDecodeError:
            # Keep a backup before replacing malformed JSON
            path.with_suffix(path.suffix + ".bak").write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    servers = data.setdefault(root_key, {})
    if not isinstance(servers, dict):
        servers = {}
        data[root_key] = servers
    servers["hermes-cortex"] = entry
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _write_codex_toml_entry(path: Path, hub_url: str, token: str, cortex_bin: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    section_re = re.compile(r"(?m)^\[mcp_servers\.hermes-cortex\][\s\S]*?(?=^\[|\Z)")
    env_block = f'CORTEX_HUB_URL = "{hub_url}"'
    if token:
        env_block += f', CORTEX_AUTH_TOKEN = "{token}"'
    env_block += ', CORTEX_SOURCE = "omarchy:codex"'
    section = (
        "[mcp_servers.hermes-cortex]\n"
        f'command = "{cortex_bin}"\n'
        'args = ["mcp-stdio"]\n'
        f"env = {{ {env_block} }}\n"
    )
    if section_re.search(existing):
        updated = section_re.sub(section + "\n", existing)
    else:
        sep = "\n\n" if existing.strip() else ""
        updated = existing.rstrip() + sep + section
    tmp = path.with_suffix(".toml.tmp")
    tmp.write_text(updated, encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def configure_omarchy_harnesses(
    hub_url: str,
    auth_token: str,
    *,
    cortex_bin: str | None = None,
    home: Path | None = None,
    apply_mcp: bool = True,
) -> dict[str, Any]:
    """Configure universal ~/.agents/AGENTS.md and all detected MCP-capable harnesses on Omarchy."""
    h = (home or Path.home()).resolve()
    bin_path = cortex_bin or shutil.which("hermes-cortex") or "hermes-cortex"
    agents_md = sync_omarchy_agents_md(hub_url, home=h)
    discovered = discover_harnesses(home=h)
    configured: list[dict[str, str]] = []

    if apply_mcp:
        for target in discovered:
            if not target.detected or target.config_path is None:
                continue
            env_map: dict[str, str] = {
                "CORTEX_HUB_URL": hub_url,
                "CORTEX_SOURCE": f"omarchy:{target.id}",
            }
            if auth_token:
                env_map["CORTEX_AUTH_TOKEN"] = auth_token

            if target.config_format == "json-mcpServers":
                _write_json_mcp_entry(
                    target.config_path,
                    {"command": bin_path, "args": ["mcp-stdio"], "env": env_map},
                    root_key="mcpServers",
                )
                configured.append({"id": target.id, "path": str(target.config_path), "mode": "stdio-mcp"})
            elif target.config_format == "opencode-json":
                _write_json_mcp_entry(
                    target.config_path,
                    {
                        "type": "local",
                        "command": [bin_path, "mcp-stdio"],
                        "environment": env_map,
                        "enabled": True,
                    },
                    root_key="mcp",
                )
                configured.append({"id": target.id, "path": str(target.config_path), "mode": "opencode-mcp"})
            elif target.config_format == "toml-codex":
                _write_codex_toml_entry(target.config_path, hub_url, auth_token, bin_path)
                configured.append({"id": target.id, "path": str(target.config_path), "mode": "codex-toml"})

    return {
        "agents_md": str(agents_md),
        "discovered": [
            {"id": t.id, "name": t.name, "detected": t.detected, "config_path": str(t.config_path) if t.config_path else None}
            for t in discovered
        ],
        "configured": configured,
    }


def universal_mcp_snippets(hub_url: str, cortex_bin: str = "hermes-cortex") -> dict[str, Any]:
    """Return universal MCP snippets (HTTP + stdio) for integrating ANY future AI harness."""
    return {
        "streamable_http": {
            "url": f"{hub_url.rstrip('/')}/mcp",
            "headers": {"Authorization": "Bearer ${CORTEX_AUTH_TOKEN}"},
        },
        "stdio": {
            "command": cortex_bin,
            "args": ["mcp-stdio"],
            "env": {
                "CORTEX_HUB_URL": hub_url.rstrip("/"),
                "CORTEX_AUTH_TOKEN": "${CORTEX_AUTH_TOKEN}",
                "CORTEX_SOURCE": "omarchy:custom",
            },
        },
    }
