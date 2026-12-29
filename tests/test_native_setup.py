from pathlib import Path
import yaml

from hermes_cortex.mcp_stdio import resolve_api_base
from hermes_cortex.service_manager import (
    ensure_local_env,
    install_hermes_plugin,
    install_systemd_user_service,
    uninstall_systemd_user_service,
)


def test_hermes_webapp_plugin_install_and_api_resolution(tmp_path: Path):
    # 1. URL normalization (Hermes Webapp vs standalone)
    assert resolve_api_base("http://192.168.1.50:9120") == "http://192.168.1.50:9120/api/plugins/hermes-cortex"
    assert resolve_api_base("http://127.0.0.1:9120/api/plugins/hermes-cortex") == "http://127.0.0.1:9120/api/plugins/hermes-cortex"
    assert resolve_api_base("http://127.0.0.1:30474") == "http://127.0.0.1:30474/api/v1"

    # 2. Universal Hermes plugin installation into ~/.hermes (+ profile)
    hermes_home = tmp_path / ".hermes"
    (hermes_home / "profiles" / "coder").mkdir(parents=True)
    (hermes_home / "config.yaml").write_text("model:\n  default: example-model-a\n", encoding="utf-8")
    (hermes_home / "profiles" / "coder" / "config.yaml").write_text("model:\n  default: example-model-b\n", encoding="utf-8")

    res = install_hermes_plugin(hermes_home=hermes_home, tei_url="http://127.0.0.1:8080")
    assert res["installed"] is True
    pdir = hermes_home / "plugins" / "hermes-cortex"
    for rel in (
        "plugin.yaml",
        "core.py",
        "__init__.py",
        "desktop/plugin.js",
        "dashboard/manifest.json",
        "dashboard/plugin_api.py",
        "dashboard/dist/index.js",
        "dashboard/dist/style.css",
    ):
        assert (pdir / rel).is_file(), f"Missing {rel}"

    cfg = yaml.safe_load((hermes_home / "config.yaml").read_text(encoding="utf-8"))
    assert "hermes-cortex" in cfg["plugins"]["enabled"]
    coder_cfg = yaml.safe_load((hermes_home / "profiles" / "coder" / "config.yaml").read_text(encoding="utf-8"))
    assert "hermes-cortex" in coder_cfg["plugins"]["enabled"]

    env_txt = (hermes_home / ".env").read_text(encoding="utf-8")
    assert "HERMES_DASHBOARD_SESSION_TOKEN=" in env_txt
    assert "CORTEX_TEI_URL=http://127.0.0.1:8080" in env_txt

    # 3. Optional local systemd --user service generation & removal
    ensure_local_env(bind_host="127.0.0.1", port=30474, home=tmp_path)
    unit_res = install_systemd_user_service(
        cortex_bin="/usr/local/bin/hermes-cortex",
        home=tmp_path,
        enable_now=False,
    )
    unit_path = Path(unit_res["unit_path"])
    assert unit_path.exists()
    rm_res = uninstall_systemd_user_service(home=tmp_path, run_systemctl=False)
    assert rm_res["removed"] is True
    assert not unit_path.exists()


def test_direct_local_mcp_mode_zero_daemon(tmp_path: Path, monkeypatch):
    """Direct local mode works directly on disk with no HTTP server."""
    from hermes_cortex.config import CortexSettings
    from hermes_cortex.models import MemoryCreate, SearchQuery
    from hermes_cortex.server import build_mcp_server
    from hermes_cortex.service import CortexService

    monkeypatch.setenv("CORTEX_DATA_DIR", str(tmp_path / "cortex-data"))
    monkeypatch.setenv("CORTEX_GIT_ENABLED", "false")
    monkeypatch.setenv("CORTEX_DIRECT_LOCAL", "1")
    monkeypatch.delenv("CORTEX_HUB_URL", raising=False)

    svc = CortexService(CortexSettings.from_env())
    try:
        mcp = build_mcp_server(svc)
        assert mcp.name == "hermes-cortex"
        saved, created = svc.save(
            MemoryCreate(
                title="Direct local mode test",
                content="Verified direct local vault access without any background server.",
                project="local-pc",
                source="omarchy:direct",
            )
        )
        assert created is True
        hits = svc.search(SearchQuery(query="direct local vault", project="local-pc"))
        assert len(hits) >= 1
        assert hits[0].memory.id == saved.id
    finally:
        svc.close()
