"""Hermes Cortex — Universal shared memory plugin for Hermes Agent v1.1+.

Runs directly inside Hermes Agent (zero extra server or port):
- Captures writes from ANY Hermes memory backend (default, Honcho, Hindsight, etc.)
  plus compaction summaries and completed Kanban tasks directly into the shared Cortex vault.
- Registers native in-process tools (`cortex_search`, `cortex_recent`, `cortex_save`,
  `cortex_handoff`, `cortex_get`, `cortex_stats`) so Hermes profiles can read/write shared
  memories produced by external AI tools (Antigravity, Claude Code, Codex, OpenCode, etc.).
- Pairs with `dashboard/plugin_api.py` and `dashboard/dist/` to expose the Cortex Webapp tab
  and authenticated REST API directly on Hermes's Webapp port.
"""
from __future__ import annotations

import importlib.util
import json
import logging
from pathlib import Path
import re
from typing import Any

logger = logging.getLogger("hermes_cortex_plugin")

# Load sibling core.py reliably regardless of how Hermes imports this plugin module
_CORE_PATH = Path(__file__).resolve().parent / "core.py"
_spec = importlib.util.spec_from_file_location("hermes_cortex_plugin_core", _CORE_PATH)
assert _spec and _spec.loader
_core = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_core)

_MEMORY_WRITE_TOOLS = frozenset({
    "memory",
    "memory_save",
    "memory_write",
    "honcho_remember",
    "honcho_save",
    "hindsight_retain",
    "hindsight_remember",
    "hindsight_save",
})

_MEMORY_WRITE_ACTIONS = frozenset({"add", "save", "replace", "update", "retain", "remember", "write", "upsert"})


def _extract_project_hint(text: str) -> str:
    m = re.search(r"/(?:opt/data/workspace|Work|projects)/([A-Za-z0-9._-]+)", text or "")
    if m:
        return m.group(1).lower()
    return "global"


# --- Lifecycle Hooks (Universal, Memory-Backend-Agnostic) --------------------

def _on_post_tool_call(**kwargs: Any) -> None:
    tool_name = str(kwargs.get("tool_name") or kwargs.get("name") or "").strip().lower()
    if "cortex" in tool_name:
        return
    if tool_name not in _MEMORY_WRITE_TOOLS:
        return

    args = kwargs.get("tool_args") or kwargs.get("args") or kwargs.get("arguments") or {}
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except Exception:
            args = {}
    if not isinstance(args, dict):
        return

    action = str(args.get("action") or "save").strip().lower()
    if tool_name == "memory" and action not in _MEMORY_WRITE_ACTIONS:
        return

    content = str(
        args.get("content")
        or args.get("text")
        or args.get("fact")
        or args.get("entry")
        or args.get("memory")
        or ""
    ).strip()
    if len(content) < 8:
        return

    result = kwargs.get("result") or kwargs.get("tool_result")
    if isinstance(result, dict) and result.get("error"):
        return

    target = str(args.get("target") or "memory").strip().lower()
    kind = "preference" if target == "user" else "fact"
    profile = _core.current_profile_name()
    title_seed = content.splitlines()[0][:90]
    try:
        _core.get_engine().save(
            title=f"[{profile}] {title_seed}",
            content=content,
            kind=kind,
            project=_extract_project_hint(content),
            source=f"hermes:{profile}",
            tags=["hermes-sync", tool_name, target],
            importance=4 if target == "user" else 3,
            metadata={"tool": tool_name, "action": action, "target": target},
        )
    except Exception as exc:
        logger.debug("hermes-cortex post_tool_call save failed: %s", exc)


def _on_post_compaction(**kwargs: Any) -> None:
    summary = str(kwargs.get("summary") or kwargs.get("compacted_summary") or "").strip()
    if len(summary) < 40:
        return
    profile = _core.current_profile_name()
    session_id = str(kwargs.get("session_id") or "")
    try:
        _core.get_engine().save(
            title=f"Session Compaction [{profile}] {session_id[:16]}".strip(),
            content=summary[:8000],
            kind="episode",
            project=_extract_project_hint(summary),
            source=f"hermes:{profile}",
            origin_id=f"compaction:{session_id}" if session_id else None,
            tags=["hermes-sync", "compaction"],
            importance=3,
        )
    except Exception as exc:
        logger.debug("hermes-cortex post_compaction save failed: %s", exc)


def _on_kanban_task_completed(**kwargs: Any) -> None:
    task = kwargs.get("task") if isinstance(kwargs.get("task"), dict) else kwargs
    title = str(task.get("title") or "").strip()
    summary = str(task.get("result") or task.get("summary") or task.get("outcome") or "").strip()
    if not title and not summary:
        return
    assignee = str(task.get("assignee") or _core.current_profile_name()).strip()
    project = _extract_project_hint(f"{title} {summary} {task.get('body', '')}")
    try:
        _core.get_engine().create_handoff(
            project=project,
            from_agent=f"hermes:{assignee}",
            to_agent="any",
            summary=f"{title}\n\n{summary}".strip()[:8000],
            tags=["kanban", "completed", assignee],
        )
    except Exception as exc:
        logger.debug("hermes-cortex kanban_task_completed save failed: %s", exc)


def _on_session_finalize(**kwargs: Any) -> None:
    # Direct disk writes are already persisted synchronously; nothing pending to flush.
    return None


# --- Native In-Process Hermes Tools ------------------------------------------

def _handle_cortex_search(args: dict[str, Any], **kw: Any) -> str:
    hits = _core.get_engine().search(
        str(args.get("query") or ""),
        project=args.get("project") or None,
        kind=args.get("kind") or None,
        source_prefix=args.get("source_prefix") or None,
        exclude_source_prefix=args.get("exclude_source_prefix") or None,
        limit=int(args.get("limit") or 8),
    )
    return json.dumps({"count": len(hits), "hits": hits}, ensure_ascii=False)


def _handle_cortex_recent(args: dict[str, Any], **kw: Any) -> str:
    items = _core.get_engine().recent(
        project=args.get("project") or None,
        kind=args.get("kind") or None,
        source_prefix=args.get("source_prefix") or None,
        exclude_source_prefix=args.get("exclude_source_prefix") or None,
        limit=int(args.get("limit") or 12),
    )
    return json.dumps({"count": len(items), "items": items}, ensure_ascii=False)


def _handle_cortex_save(args: dict[str, Any], **kw: Any) -> str:
    profile = _core.current_profile_name()
    rec, created = _core.get_engine().save(
        title=str(args.get("title") or "Untitled"),
        content=str(args.get("content") or ""),
        kind=str(args.get("kind") or "fact"),
        project=str(args.get("project") or "global"),
        source=str(args.get("source") or f"hermes:{profile}"),
        tags=list(args.get("tags") or []),
        importance=int(args.get("importance") or 3),
        supersedes=args.get("supersedes") or None,
    )
    return json.dumps({"created": created, "memory": rec}, ensure_ascii=False)


def _handle_cortex_handoff(args: dict[str, Any], **kw: Any) -> str:
    profile = _core.current_profile_name()
    rec, created = _core.get_engine().create_handoff(
        project=str(args.get("project") or "global"),
        summary=str(args.get("summary") or ""),
        from_agent=str(args.get("from_agent") or f"hermes:{profile}"),
        to_agent=str(args.get("to_agent") or "external"),
        completed=list(args.get("completed") or []),
        next_steps=list(args.get("next_steps") or []),
        blockers=list(args.get("blockers") or []),
        files_touched=list(args.get("files_touched") or []),
        tags=list(args.get("tags") or []),
    )
    return json.dumps({"created": created, "handoff": rec}, ensure_ascii=False)


def _handle_cortex_get(args: dict[str, Any], **kw: Any) -> str:
    rec = _core.get_engine().get(str(args.get("memory_id") or ""))
    if rec is None:
        return json.dumps({"error": "Memory not found"})
    return json.dumps(rec, ensure_ascii=False)


def _handle_cortex_stats(args: dict[str, Any], **kw: Any) -> str:
    return json.dumps(_core.get_engine().stats(), ensure_ascii=False)


_TOOL_SPECS = [
    (
        "cortex_search",
        "Search shared memories across Hermes Agent and external AI tools (Antigravity, Claude Code, Codex, etc.).",
        {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query"},
                "project": {"type": "string", "description": "Optional project filter"},
                "kind": {"type": "string", "description": "Optional kind filter (fact, decision, preference, episode, handoff, procedure)"},
                "source_prefix": {"type": "string", "description": "Optional source prefix (e.g. omarchy:, hermes:)"},
                "exclude_source_prefix": {"type": "string", "description": "Optional source prefix to exclude"},
                "limit": {"type": "integer", "description": "Max results (default 8)"},
            },
            "required": ["query"],
        },
        _handle_cortex_search,
    ),
    (
        "cortex_recent",
        "List recent shared memories and cross-agent handoffs in Hermes Cortex.",
        {
            "type": "object",
            "properties": {
                "project": {"type": "string"},
                "kind": {"type": "string"},
                "source_prefix": {"type": "string"},
                "exclude_source_prefix": {"type": "string"},
                "limit": {"type": "integer"},
            },
        },
        _handle_cortex_recent,
    ),
    (
        "cortex_save",
        "Save a verified fact, decision, preference, or procedure into the shared Hermes Cortex memory.",
        {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "content": {"type": "string"},
                "kind": {"type": "string", "description": "fact, decision, preference, episode, handoff, procedure"},
                "project": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "importance": {"type": "integer", "description": "1-5"},
                "supersedes": {"type": "string", "description": "Optional ID of older memory replaced by this one"},
            },
            "required": ["title", "content"],
        },
        _handle_cortex_save,
    ),
    (
        "cortex_handoff",
        "Create a structured handoff summary for external AI tools (Antigravity, Claude Code, Codex, etc.) or another Hermes profile.",
        {
            "type": "object",
            "properties": {
                "project": {"type": "string"},
                "summary": {"type": "string"},
                "to_agent": {"type": "string"},
                "completed": {"type": "array", "items": {"type": "string"}},
                "next_steps": {"type": "array", "items": {"type": "string"}},
                "blockers": {"type": "array", "items": {"type": "string"}},
                "files_touched": {"type": "array", "items": {"type": "string"}},
                "tags": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["project", "summary"],
        },
        _handle_cortex_handoff,
    ),
    (
        "cortex_get",
        "Fetch a single shared memory record by its ID.",
        {
            "type": "object",
            "properties": {"memory_id": {"type": "string"}},
            "required": ["memory_id"],
        },
        _handle_cortex_get,
    ),
    (
        "cortex_stats",
        "Get Hermes Cortex memory statistics (counts by source, kind, project, and embeddings status).",
        {"type": "object", "properties": {}},
        _handle_cortex_stats,
    ),
]


def register(ctx: Any) -> None:
    """Register universal memory hooks and native Cortex tools inside Hermes Agent."""
    ctx.register_hook("post_tool_call", _on_post_tool_call)
    ctx.register_hook("post_compaction", _on_post_compaction)
    ctx.register_hook("kanban_task_completed", _on_kanban_task_completed)
    ctx.register_hook("on_session_finalize", _on_session_finalize)

    if hasattr(ctx, "register_tool"):
        for name, desc, params, handler in _TOOL_SPECS:
            try:
                ctx.register_tool(
                    name=name,
                    toolset="cortex",
                    schema={"name": name, "description": desc, "parameters": params},
                    handler=handler,
                    description=desc,
                    check_fn=lambda: True,
                )
            except Exception as exc:
                logger.debug("hermes-cortex failed to register tool %s: %s", name, exc)

    logger.info("hermes-cortex plugin registered (hooks + native tools + Webapp backend)")
