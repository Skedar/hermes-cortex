"""CLI entrypoint for hermes-cortex (install-plugin, connect, search, save, mcp-stdio, optional serve)."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
from typing import Any

import httpx
import uvicorn

from hermes_cortex import __version__
from hermes_cortex.config import CortexSettings
from hermes_cortex.mcp_stdio import build_auth_headers, resolve_api_base, run_stdio_proxy
from hermes_cortex.omarchy import configure_omarchy_harnesses, discover_harnesses, universal_mcp_snippets
from hermes_cortex.server import create_app
from hermes_cortex.service import CortexService
from hermes_cortex.service_manager import (
    UNIT_NAME,
    detect_lan_ip,
    ensure_local_env,
    install_desktop_ui_plugin,
    install_hermes_plugin,
    install_systemd_user_service,
    uninstall_systemd_user_service,
)


def _load_saved_env() -> dict[str, str]:
    env_path = Path.home() / ".config" / "hermes-cortex" / "env"
    out: dict[str, str] = {}
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                out[k.strip()] = v.strip()
    return out


def _resolve_hub_and_token(args: argparse.Namespace, settings: CortexSettings) -> tuple[str, str]:
    saved = _load_saved_env()
    hub = (
        getattr(args, "hub_url", None)
        or os.environ.get("CORTEX_HUB_URL")
        or saved.get("CORTEX_HUB_URL")
        or settings.hub_url
    ).rstrip("/")
    tok = (
        getattr(args, "token", None)
        or os.environ.get("CORTEX_AUTH_TOKEN")
        or saved.get("CORTEX_AUTH_TOKEN")
        or settings.auth_token
    )
    return hub, tok


def _http_json(method: str, url: str, token: str, **kwargs: Any) -> dict[str, Any]:
    with httpx.Client(timeout=httpx.Timeout(15.0, connect=4.0), trust_env=False) as client:
        r = client.request(method, url, headers=build_auth_headers(token), **kwargs)
        r.raise_for_status()
        return r.json()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="hermes-cortex",
        description="Shared bidirectional memory and handoff plugin for Hermes Agent and external AI tools.",
    )
    parser.add_argument("--version", action="version", version=f"hermes-cortex {__version__}")
    sub = parser.add_subparsers(dest="cmd", required=True)

    # 1. Universal Hermes Plugin installer (runs directly inside Hermes Webapp + hooks + native tools)
    p_inst = sub.add_parser(
        "install-plugin",
        help="Install the hermes-cortex plugin (Webapp tab, REST API, hooks, tools) directly inside Hermes",
    )
    p_inst.add_argument("--hermes-home", default=None, help="Path to HERMES_HOME (default: $HERMES_HOME or ~/.hermes)")
    p_inst.add_argument("--tei-url", default="", help="Optional local TEI embeddings URL (e.g. http://127.0.0.1:8080)")
    p_inst.add_argument("--webapp-url", default="http://127.0.0.1:9120", help="Your Hermes Webapp URL for connecting local AI tools")
    p_inst.add_argument("--connect-local", action="store_true", help="Also connect external AI tools on this machine to the Hermes Webapp")

    # 2. Client connect for same PC, notebook on LAN, or Tailscale pointing to Hermes Webapp
    p_conn = sub.add_parser(
        "connect",
        help="Connect all detected external AI tools (Antigravity, Claude Code, Codex, etc.) to your Hermes Webapp",
    )
    p_conn.add_argument("--hub-url", required=True, help="Hermes Webapp URL (e.g. http://127.0.0.1:9120 or http://192.168.1.50:9120)")
    p_conn.add_argument("--token", required=True, help="HERMES_DASHBOARD_SESSION_TOKEN from your Hermes .env")

    # 3. Optional standalone local/LAN setup (for setups without Hermes Webapp)
    p_init = sub.add_parser(
        "init",
        help="Optional standalone setup: install Hermes plugin + local systemd --user server + connect AI tools",
    )
    mode_group = p_init.add_mutually_exclusive_group()
    mode_group.add_argument("--local", action="store_true", help="Bind 127.0.0.1 only (single PC, default)")
    mode_group.add_argument("--lan", action="store_true", help="Bind 0.0.0.0 so another PC/notebook on LAN/Tailscale can connect")
    p_init.add_argument("--port", type=int, default=30474)
    p_init.add_argument("--tei-url", default="", help="Optional local TEI embeddings URL")
    p_init.add_argument("--no-service", action="store_true", help="Skip systemd --user service installation")

    p_svc = sub.add_parser("service", help="Manage the optional local systemd --user service")
    p_svc.add_argument("action", choices=["install", "uninstall", "status", "restart"])

    p_serve = sub.add_parser("serve", help="Run the standalone Cortex HTTP/MCP server in foreground")
    p_serve.add_argument("--host", default=None)
    p_serve.add_argument("--port", type=int, default=None)

    sub.add_parser("mcp-stdio", help="Run local stdio MCP bridge (connects to Hermes Webapp plugin API, or local vault if no URL)")
    sub.add_parser("reindex", help="Rebuild the local SQLite FTS5 + embedding index from the Markdown vault")

    p_health = sub.add_parser("health", help="Check Cortex health and memory stats")
    p_health.add_argument("--hub-url", default=None)

    p_search = sub.add_parser("search", help="Search shared memories")
    p_search.add_argument("query")
    p_search.add_argument("--project", default=None)
    p_search.add_argument("--kind", default=None)
    p_search.add_argument("--limit", type=int, default=8)
    p_search.add_argument("--hub-url", default=None)

    p_save = sub.add_parser("save", help="Save a memory to Hermes Cortex")
    p_save.add_argument("--title", required=True)
    p_save.add_argument("--content", required=True)
    p_save.add_argument("--kind", default="fact")
    p_save.add_argument("--project", default="global")
    p_save.add_argument("--source", default="omarchy:cli")
    p_save.add_argument("--tags", default="")
    p_save.add_argument("--importance", type=int, default=3)
    p_save.add_argument("--hub-url", default=None)

    p_om = sub.add_parser("setup-omarchy", help="Auto-discover and connect all Omarchy AI tools + ~/.agents/AGENTS.md")
    p_om.add_argument("--hub-url", default=None)
    p_om.add_argument("--token", default=None)
    p_om.add_argument("--dry-run", action="store_true")

    p_snip = sub.add_parser("mcp-snippet", help="Print universal MCP config snippets for any AI client")
    p_snip.add_argument("--hub-url", default=None)

    args = parser.parse_args(argv)
    settings = CortexSettings.from_env()

    if args.cmd == "install-plugin":
        hh = Path(args.hermes_home).expanduser() if args.hermes_home else None
        res = install_hermes_plugin(hermes_home=hh, tei_url=args.tei_url)
        if not res.get("installed"):
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 1
        token = res.pop("session_token", "")
        webapp_url = args.webapp_url.strip().rstrip("/")
        out: dict[str, Any] = {
            **res,
            "webapp_tab": f"{webapp_url}/cortex",
            "api_base": f"{webapp_url}/api/plugins/hermes-cortex",
            "connect_command": f"hermes-cortex connect --hub-url {webapp_url} --token <HERMES_DASHBOARD_SESSION_TOKEN>",
            "note": "Restart Hermes gateway/webapp to activate the Cortex tab and /api/plugins/hermes-cortex endpoints.",
        }
        if args.connect_local and token:
            ensure_local_env(hub_url=webapp_url, auth_token=token)
            om = configure_omarchy_harnesses(webapp_url, token)
            out["local_tools_configured"] = om["configured"]
            out["agents_md"] = om["agents_md"]
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0

    if args.cmd == "connect":
        hub = args.hub_url.strip().rstrip("/")
        tok = args.token.strip()
        ensure_local_env(hub_url=hub, auth_token=tok)
        omarchy_res = configure_omarchy_harnesses(hub, tok)
        desktop_ui = install_desktop_ui_plugin()
        out = {
            "connected_hub": hub,
            "api_base": resolve_api_base(hub),
            "agents_md": omarchy_res["agents_md"],
            "harnesses_configured": omarchy_res["configured"],
            "hermes_desktop_ui": desktop_ui,
        }
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0

    if args.cmd == "init":
        bind_host = "0.0.0.0" if args.lan else "127.0.0.1"
        env_vals = ensure_local_env(bind_host=bind_host, port=args.port, tei_url=args.tei_url)
        local_url = f"http://127.0.0.1:{args.port}"
        svc_res = (
            {"skipped": True}
            if args.no_service
            else install_systemd_user_service(enable_now=True)
        )
        hermes_res = install_hermes_plugin(tei_url=args.tei_url, session_token=env_vals["CORTEX_AUTH_TOKEN"])
        hermes_res.pop("session_token", None)
        omarchy_res = configure_omarchy_harnesses(local_url, env_vals["CORTEX_AUTH_TOKEN"])
        out = {
            "mode": "lan" if args.lan else "local",
            "hub_url": env_vals["CORTEX_HUB_URL"],
            "service": svc_res,
            "local_hermes": hermes_res,
            "harnesses_configured": omarchy_res["configured"],
            "agents_md": omarchy_res["agents_md"],
        }
        if args.lan:
            out["notebook_connect_hint"] = (
                f"hermes-cortex connect --hub-url http://{detect_lan_ip()}:{args.port} --token <TOKEN_FROM_~/.config/hermes-cortex/env>"
            )
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0

    if args.cmd == "service":
        if args.action == "install":
            print(json.dumps(install_systemd_user_service(enable_now=True), indent=2))
            return 0
        if args.action == "uninstall":
            print(json.dumps(uninstall_systemd_user_service(), indent=2))
            return 0
        if args.action == "restart":
            subprocess.run(["systemctl", "--user", "restart", UNIT_NAME], check=True)
            print(f"Restarted {UNIT_NAME}")
            return 0
        if args.action == "status":
            res = subprocess.run(["systemctl", "--user", "status", "--no-pager", UNIT_NAME], check=False)
            return res.returncode

    if args.cmd == "serve":
        host = args.host or settings.host
        port = args.port or settings.port
        app = create_app(settings)
        uvicorn.run(app, host=host, port=port, log_level="info")
        return 0

    if args.cmd == "mcp-stdio":
        run_stdio_proxy()
        return 0

    if args.cmd == "reindex":
        svc = CortexService(settings)
        try:
            print(json.dumps(svc.reindex_from_vault(), indent=2))
        finally:
            svc.close()
        return 0

    if args.cmd == "health":
        hub, tok = _resolve_hub_and_token(args, settings)
        api_base = resolve_api_base(hub)
        health_url = f"{api_base}/health" if "/api/plugins/" in api_base else f"{hub}/health"
        h = _http_json("GET", health_url, tok)
        out = {"health": h}
        try:
            out["stats"] = _http_json("GET", f"{api_base}/stats", tok)
        except Exception as exc:
            out["stats_error"] = str(exc)
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0

    if args.cmd == "search":
        hub, tok = _resolve_hub_and_token(args, settings)
        api_base = resolve_api_base(hub)
        body = {"query": args.query, "project": args.project, "kind": args.kind, "limit": args.limit}
        res = _http_json("POST", f"{api_base}/search", tok, json=body)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    if args.cmd == "save":
        hub, tok = _resolve_hub_and_token(args, settings)
        api_base = resolve_api_base(hub)
        tags = [t.strip() for t in args.tags.split(",") if t.strip()]
        body = {
            "title": args.title,
            "content": args.content,
            "kind": args.kind,
            "project": args.project,
            "source": args.source,
            "tags": tags,
            "importance": args.importance,
        }
        res = _http_json("POST", f"{api_base}/memories", tok, json=body)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    if args.cmd == "setup-omarchy":
        hub, tok = _resolve_hub_and_token(args, settings)
        if args.dry_run:
            found = discover_harnesses()
            print(json.dumps([{"id": t.id, "name": t.name, "detected": t.detected, "config_path": str(t.config_path)} for t in found], indent=2))
            return 0
        res = configure_omarchy_harnesses(hub, tok)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    if args.cmd == "mcp-snippet":
        hub, _ = _resolve_hub_and_token(args, settings)
        print(json.dumps(universal_mcp_snippets(hub), indent=2))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
