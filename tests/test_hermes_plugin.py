import importlib.util
import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_hermes_plugin_hooks_tools_and_webapp_api(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes"))
    monkeypatch.setenv("CORTEX_GIT_ENABLED", "false")
    monkeypatch.delenv("CORTEX_DATA_DIR", raising=False)
    monkeypatch.delenv("CORTEX_TEI_URL", raising=False)

    plugin_root = Path(__file__).resolve().parents[1] / "hermes_plugin" / "hermes_cortex"
    plugin_mod = _load_module("hermes_cortex_plugin_test", plugin_root / "__init__.py")
    plugin_mod._core._ENGINE = None  # force fresh engine in tmp_path

    hooks = []
    tools = {}

    class FakeCtx:
        def register_hook(self, name, cb):
            hooks.append(name)

        def register_tool(self, name, toolset, schema, handler, **kwargs):
            tools[name] = handler

    plugin_mod.register(FakeCtx())
    assert set(hooks) == {
        "post_tool_call",
        "post_compaction",
        "kanban_task_completed",
        "on_session_finalize",
    }
    assert {"cortex_search", "cortex_recent", "cortex_save", "cortex_handoff", "cortex_get", "cortex_stats"} <= set(tools)

    # 1. Universal memory writes from default memory + Hindsight captured directly into vault
    plugin_mod._on_post_tool_call(
        tool_name="memory",
        tool_args={"action": "add", "target": "memory", "content": "Project uses local TEI embeddings at http://127.0.0.1:8080"},
        result={"ok": True},
    )
    plugin_mod._on_post_tool_call(
        tool_name="hindsight_retain",
        tool_args={"content": "User prefers unified Hermes Webapp plugin for shared memory"},
        result={"ok": True},
    )
    # Anti-loop + read-only ignored
    plugin_mod._on_post_tool_call(
        tool_name="cortex_save",
        tool_args={"content": "Should never loop back into hook"},
        result={"ok": True},
    )
    plugin_mod._on_post_tool_call(
        tool_name="memory",
        tool_args={"action": "read", "content": "ignored"},
        result={"ok": True},
    )

    # 2. Native in-process Hermes tool can search captured memories immediately
    search_res = json.loads(tools["cortex_search"]({"query": "Hindsight unified Hermes Webapp"}))
    assert search_res["count"] >= 1
    assert any("unified Hermes Webapp" in h["memory"]["content"] for h in search_res["hits"])

    # 3. Webapp dashboard/plugin_api.py mounts cleanly at /api/plugins/hermes-cortex
    api_mod = _load_module("hermes_cortex_api_test", plugin_root / "dashboard" / "plugin_api.py")
    api_mod._core._ENGINE = plugin_mod._core.get_engine()

    app = FastAPI()
    app.include_router(api_mod.router, prefix="/api/plugins/hermes-cortex")
    client = TestClient(app)

    r_health = client.get("/api/plugins/hermes-cortex/health")
    assert r_health.status_code == 200
    assert r_health.json()["mode"] == "hermes-webapp-plugin"

    # External AI tool writes a handoff via Webapp plugin API
    r_ho = client.post(
        "/api/plugins/hermes-cortex/handoffs",
        json={
            "project": "cortex",
            "from_agent": "omarchy:antigravity",
            "to_agent": "hermes:default",
            "summary": "Finished unified Webapp plugin tab and verified bidirectional sync.",
            "next_steps": ["Test Cortex tab in Hermes Webapp"],
        },
    )
    assert r_ho.status_code == 200
    assert r_ho.json()["created"] is True

    # Hermes native tool sees the external tool's handoff immediately
    recent_ext = json.loads(tools["cortex_recent"]({"source_prefix": "omarchy:"}))
    assert recent_ext["count"] == 1
    assert "unified Webapp plugin tab" in recent_ext["items"][0]["content"]
