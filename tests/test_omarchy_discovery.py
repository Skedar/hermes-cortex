import json
from pathlib import Path

from hermes_cortex.omarchy import configure_omarchy_harnesses, discover_harnesses, sync_omarchy_agents_md


def test_omarchy_discovery_and_idempotent_setup(tmp_path: Path):
    # Simulate an Omarchy home with Antigravity, Claude Code, Codex, and OpenCode
    (tmp_path / ".agents").mkdir()
    (tmp_path / ".agents" / "AGENTS.md").write_text("# User Rules\nKeep it clean.\n", encoding="utf-8")
    (tmp_path / ".gemini" / "config").mkdir(parents=True)
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".codex").mkdir()
    (tmp_path / ".config" / "opencode").mkdir(parents=True)

    discovered = {t.id: t for t in discover_harnesses(home=tmp_path)}
    assert discovered["antigravity"].detected is True
    assert discovered["claude-code"].detected is True
    assert discovered["codex"].detected is True
    assert discovered["opencode"].detected is True

    res1 = configure_omarchy_harnesses(
        "http://192.168.1.50:9120",
        "tok-abc",
        cortex_bin="/usr/local/bin/hermes-cortex",
        home=tmp_path,
    )
    assert len(res1["configured"]) >= 4

    # Verify AGENTS.md preserves user rules and is idempotent on re-run
    agents_txt = (tmp_path / ".agents" / "AGENTS.md").read_text(encoding="utf-8")
    assert "Keep it clean." in agents_txt
    assert "hermes-cortex:start" in agents_txt
    sync_omarchy_agents_md("http://192.168.1.50:9120", home=tmp_path)
    agents_txt2 = (tmp_path / ".agents" / "AGENTS.md").read_text(encoding="utf-8")
    assert agents_txt2.count("hermes-cortex:start") == 1

    # Verify Antigravity JSON and Codex TOML
    ag_cfg = json.loads((tmp_path / ".gemini" / "config" / "mcp_config.json").read_text(encoding="utf-8"))
    assert ag_cfg["mcpServers"]["hermes-cortex"]["command"] == "/usr/local/bin/hermes-cortex"
    codex_toml = (tmp_path / ".codex" / "config.toml").read_text(encoding="utf-8")
    assert "[mcp_servers.hermes-cortex]" in codex_toml
    assert "http://192.168.1.50:9120" in codex_toml
