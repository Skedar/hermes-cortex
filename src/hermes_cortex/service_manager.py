"""Hermes plugin installation and optional local systemd --user service helpers."""
from __future__ import annotations

import importlib.resources
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
from typing import Any

import yaml

UNIT_NAME = "hermes-cortex.service"

_PLUGIN_REL_FILES = (
    "plugin.yaml",
    "core.py",
    "__init__.py",
    "desktop/plugin.js",
    "dashboard/manifest.json",
    "dashboard/plugin_api.py",
    "dashboard/dist/index.js",
    "dashboard/dist/style.css",
)


def detect_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("1.1.1.1", 80))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def ensure_local_env(
    *,
    bind_host: str = "127.0.0.1",
    port: int = 30474,
    hub_url: str | None = None,
    auth_token: str | None = None,
    tei_url: str = "",
    home: Path | None = None,
) -> dict[str, str]:
    """Create or update ~/.config/hermes-cortex/env (chmod 600) with stable credentials."""
    h = (home or Path.home()).resolve()
    env_path = h / ".config" / "hermes-cortex" / "env"
    env_path.parent.mkdir(parents=True, exist_ok=True)

    existing: dict[str, str] = {}
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                existing[k.strip()] = v.strip()

    token = (auth_token if auth_token is not None else existing.get("CORTEX_AUTH_TOKEN")) or secrets.token_hex(32)
    resolved_hub = (hub_url or f"http://{'127.0.0.1' if bind_host == '127.0.0.1' else detect_lan_ip()}:{port}").rstrip("/")
    data_dir = existing.get("CORTEX_DATA_DIR") or str(h / ".local" / "share" / "hermes-cortex")

    values = {
        "CORTEX_DATA_DIR": data_dir,
        "CORTEX_HOST": bind_host,
        "CORTEX_PORT": str(port),
        "CORTEX_HUB_URL": resolved_hub,
        "CORTEX_AUTH_TOKEN": token,
        "CORTEX_GIT_ENABLED": existing.get("CORTEX_GIT_ENABLED", "true"),
        "CORTEX_REDACT_SECRETS": existing.get("CORTEX_REDACT_SECRETS", "true"),
    }
    if tei_url or existing.get("CORTEX_TEI_URL"):
        values["CORTEX_TEI_URL"] = tei_url or existing["CORTEX_TEI_URL"]

    tmp = env_path.with_suffix(".tmp")
    tmp.write_text("\n".join(f"{k}={v}" for k, v in values.items()) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, env_path)
    return values


def render_systemd_unit(cortex_bin: str, env_path: Path) -> str:
    return f"""[Unit]
Description=Hermes Cortex — Shared Bidirectional AI Memory Hub
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
EnvironmentFile={env_path}
ExecStart={cortex_bin} serve
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
"""


def install_systemd_user_service(
    *,
    cortex_bin: str | None = None,
    home: Path | None = None,
    enable_now: bool = True,
) -> dict[str, Any]:
    """Install and optionally start a local systemd --user service (no sudo required)."""
    h = (home or Path.home()).resolve()
    bin_path = cortex_bin or shutil.which("hermes-cortex") or str(h / ".local" / "bin" / "hermes-cortex")
    env_path = h / ".config" / "hermes-cortex" / "env"
    unit_dir = h / ".config" / "systemd" / "user"
    unit_dir.mkdir(parents=True, exist_ok=True)
    unit_path = unit_dir / UNIT_NAME
    unit_path.write_text(render_systemd_unit(bin_path, env_path), encoding="utf-8")

    started = False
    systemd_note = "written"
    if enable_now and shutil.which("systemctl"):
        try:
            subprocess.run(["systemctl", "--user", "daemon-reload"], check=True, capture_output=True, timeout=10)
            subprocess.run(["systemctl", "--user", "enable", "--now", UNIT_NAME], check=True, capture_output=True, timeout=15)
            subprocess.run(["systemctl", "--user", "restart", UNIT_NAME], check=True, capture_output=True, timeout=15)
            started = True
            systemd_note = "enabled and started"
        except (OSError, subprocess.SubprocessError) as exc:
            systemd_note = f"unit written; systemctl failed: {exc}"
    return {"unit_path": str(unit_path), "started": started, "status": systemd_note}


def uninstall_systemd_user_service(*, home: Path | None = None, run_systemctl: bool = True) -> dict[str, Any]:
    h = (home or Path.home()).resolve()
    unit_path = h / ".config" / "systemd" / "user" / UNIT_NAME
    if run_systemctl and shutil.which("systemctl"):
        subprocess.run(["systemctl", "--user", "disable", "--now", UNIT_NAME], check=False, capture_output=True, timeout=10)
    removed = False
    if unit_path.exists():
        unit_path.unlink()
        removed = True
    if run_systemctl and shutil.which("systemctl"):
        subprocess.run(["systemctl", "--user", "daemon-reload"], check=False, capture_output=True, timeout=10)
    return {"unit_path": str(unit_path), "removed": removed}


def _load_bundled_plugin_files() -> dict[str, str]:
    """Read all files of the bundled hermes-cortex plugin from package data or repo checkout."""
    files: dict[str, str] = {}
    try:
        pkg_root = importlib.resources.files("hermes_cortex").joinpath("plugin_bundle")
        for rel in _PLUGIN_REL_FILES:
            node = pkg_root
            for part in rel.split("/"):
                node = node.joinpath(part)
            if node.is_file():
                files[rel] = node.read_text(encoding="utf-8")
    except Exception:
        pass
    if len(files) == len(_PLUGIN_REL_FILES):
        return files

    files = {}
    repo_dir = Path(__file__).resolve().parents[2] / "hermes_plugin" / "hermes_cortex"
    for rel in _PLUGIN_REL_FILES:
        p = repo_dir / rel
        if p.is_file():
            files[rel] = p.read_text(encoding="utf-8")
    return files


def _upsert_env_file(env_path: Path, updates: dict[str, str], *, preserve_existing: set[str] | None = None) -> dict[str, str]:
    preserve = preserve_existing or set()
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    existing: dict[str, str] = {}
    for line in lines:
        s = line.strip()
        if s and not s.startswith("#") and "=" in s:
            k, v = s.split("=", 1)
            existing[k.strip()] = v.strip()

    final_targets: dict[str, str] = {}
    for k, v in updates.items():
        if k in preserve and existing.get(k):
            final_targets[k] = existing[k]
        else:
            final_targets[k] = v

    updated_lines: list[str] = []
    seen: set[str] = set()
    for line in lines:
        s = line.strip()
        if s and not s.startswith("#") and "=" in s:
            k = s.split("=", 1)[0].strip()
            if k in final_targets:
                updated_lines.append(f"{k}={final_targets[k]}")
                seen.add(k)
                continue
        updated_lines.append(line)
    for k, v in final_targets.items():
        if k not in seen:
            updated_lines.append(f"{k}={v}")

    tmp_env = env_path.with_suffix(".env.tmp")
    tmp_env.write_text("\n".join(updated_lines) + "\n", encoding="utf-8")
    os.chmod(tmp_env, 0o600)
    os.replace(tmp_env, env_path)
    return final_targets


def install_hermes_plugin(
    *,
    hermes_home: Path | None = None,
    tei_url: str = "",
    session_token: str | None = None,
    enable_all_profiles: bool = True,
) -> dict[str, Any]:
    """Install the self-contained hermes-cortex plugin (Webapp tab + API + hooks + tools) into Hermes."""
    hh = (hermes_home or Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes")).resolve()
    if not hh.exists():
        return {"installed": False, "reason": f"Hermes home not found at {hh}"}

    plugin_files = _load_bundled_plugin_files()
    if len(plugin_files) < len(_PLUGIN_REL_FILES):
        return {"installed": False, "reason": "Bundled hermes-cortex plugin files not found"}

    plugin_dir = hh / "plugins" / "hermes-cortex"
    for rel, content in plugin_files.items():
        dest = plugin_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")

    # Clean up legacy hermes-cortex-sync folder if present
    legacy_dir = hh / "plugins" / "hermes-cortex-sync"
    if legacy_dir.exists():
        shutil.rmtree(legacy_dir, ignore_errors=True)

    # Ensure HERMES_DASHBOARD_SESSION_TOKEN (and optional CORTEX_TEI_URL) in .env
    env_updates: dict[str, str] = {
        "HERMES_DASHBOARD_SESSION_TOKEN": session_token or secrets.token_urlsafe(36),
    }
    if tei_url:
        env_updates["CORTEX_TEI_URL"] = tei_url.rstrip("/")
    env_written = _upsert_env_file(
        hh / ".env",
        env_updates,
        preserve_existing={"HERMES_DASHBOARD_SESSION_TOKEN"} if session_token is None else set(),
    )

    # Enable plugin in root config.yaml (and profiles if requested)
    config_paths = [hh / "config.yaml"]
    if enable_all_profiles and (hh / "profiles").is_dir():
        for prof_dir in sorted((hh / "profiles").iterdir()):
            if prof_dir.is_dir() and (prof_dir / "config.yaml").exists():
                config_paths.append(prof_dir / "config.yaml")

    updated_configs: list[str] = []
    for cfg_path in config_paths:
        cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) if cfg_path.exists() else {}
        if not isinstance(cfg, dict):
            cfg = {}
        psec = cfg.setdefault("plugins", {})
        if isinstance(psec, dict):
            en = [p for p in (psec.get("enabled") or []) if p != "hermes-cortex-sync"]
            dis = [p for p in (psec.get("disabled") or []) if p not in ("hermes-cortex", "hermes-cortex-sync")]
            if "hermes-cortex" not in en:
                en.append("hermes-cortex")
            psec["enabled"] = en
            psec["disabled"] = dis
        # Remove obsolete self-loopback MCP entry on port 30474 if present
        mcps = cfg.get("mcp_servers")
        if isinstance(mcps, dict) and "hermes-cortex" in mcps:
            url = str((mcps["hermes-cortex"] or {}).get("url") or "")
            if ":30474" in url:
                mcps.pop("hermes-cortex", None)

        tmp_cfg = cfg_path.with_suffix(".yaml.tmp")
        tmp_cfg.write_text(yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True), encoding="utf-8")
        os.chmod(tmp_cfg, 0o600)
        os.replace(tmp_cfg, cfg_path)
        updated_configs.append(str(cfg_path))

    return {
        "installed": True,
        "hermes_home": str(hh),
        "plugin_dir": str(plugin_dir),
        "vault_dir": str(hh / "cortex" / "vault"),
        "session_token": env_written["HERMES_DASHBOARD_SESSION_TOKEN"],
        "configs_updated": updated_configs,
    }


def install_desktop_ui_plugin(*, hermes_home: Path | None = None) -> dict[str, Any]:
    """Install the desktop/webapp UI half into ~/.hermes/desktop-plugins/hermes-cortex/ if ~/.hermes exists."""
    hh = (hermes_home or Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes")).resolve()
    if not hh.exists():
        return {"installed": False, "reason": f"Hermes home not found at {hh}"}
    plugin_files = _load_bundled_plugin_files()
    js = plugin_files.get("desktop/plugin.js")
    if not js:
        return {"installed": False, "reason": "Bundled desktop/plugin.js not found"}
    dest = hh / "desktop-plugins" / "hermes-cortex" / "plugin.js"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(js, encoding="utf-8")
    return {"installed": True, "path": str(dest)}


def install_local_hermes_bridge(
    hub_url: str,
    auth_token: str,
    *,
    hermes_home: Path | None = None,
) -> dict[str, Any]:
    """Backwards-compatible alias that installs the unified hermes-cortex plugin into Hermes."""
    return install_hermes_plugin(hermes_home=hermes_home, session_token=auth_token or None)
