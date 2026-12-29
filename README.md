<p align="center">
  <img src="assets/banner.png" alt="Hermes Cortex — One shared memory for Hermes Agent & external AI tools" width="100%">
</p>

<h1 align="center">Hermes Cortex</h1>

<p align="center">
  Shared bidirectional memory between <a href="https://github.com/NousResearch/hermes-agent">Hermes Agent</a> and external AI tools (Google Antigravity, Claude Code, Codex, OpenCode, Cursor, Pi, or any MCP-compatible client).
</p>

## Why this exists

If you use **Hermes Agent** as your main assistant, you quickly run into a practical limitation with today's AI subscriptions: services like **Claude** (Anthropic) and **Google Gemini / Antigravity** do not allow you to use a regular consumer subscription through third-party APIs or external agent integrations. To run those models legally inside Hermes, you either have to pay separately per API token, buy extra credits, or upgrade to a business/API billing account.

In practice, that forces you to split your workflow across separate tools: Hermes handles your main assistant, automations, and background work, while you open Antigravity, Claude Code, Codex, or another tool directly under your existing subscription to code, debug, or research. Without a shared memory layer, those two worlds don't talk to each other — Hermes has no idea what you changed in Antigravity, and Antigravity starts every session blind to what Hermes already learned.

**Hermes Cortex keeps everything as one single system.**

- It installs **directly inside Hermes Agent as a single self-contained plugin** — adding a **Cortex** tab and REST API (`/api/plugins/hermes-cortex`) right inside the Hermes Webapp (`:9120`), with no separate server, no extra port, and no extra process to manage.
- Everything Hermes saves — regardless of whether Hermes uses its default memory, Honcho, Hindsight, or another backend — is stored in the shared Cortex vault and becomes immediately searchable from your external AI tools.
- Decisions, bug fixes, context, and handoffs recorded in Antigravity, Claude Code, Codex, OpenCode, Cursor, or Pi are written back to Hermes Cortex so Hermes can read them immediately via its native `cortex_*` tools.
- Storage uses plain Markdown files (versioned with Git) and SQLite FTS5, so indexing and searching your memory consumes zero LLM API tokens.

## How it works

1. **Runs inside Hermes Agent (`$HERMES_HOME/plugins/hermes-cortex/`):**
   - **Lifecycle hooks** (`post_tool_call`, `post_compaction`, `kanban_task_completed`, `on_session_finalize`) capture memories from any Hermes memory provider directly to disk.
   - **Native Hermes tools** (`cortex_search`, `cortex_recent`, `cortex_save`, `cortex_handoff`, `cortex_get`, `cortex_stats`) let every Hermes profile query and update the shared memory in-process.
   - **Webapp tab & API** (`dashboard/plugin_api.py` + `dashboard/dist/`) add a **Cortex** page inside Hermes Webapp (`/cortex`) and expose `/api/plugins/hermes-cortex/...` protected by Hermes's built-in authentication (`HERMES_DASHBOARD_SESSION_TOKEN` + Webapp login).
2. **One installation method everywhere:**
   - Whether Hermes runs on your PC, a Linux server, or TrueNAS SCALE, the plugin installs the exact same way inside `$HERMES_HOME/plugins/hermes-cortex/`.
   - The only thing that changes between single-PC and LAN/Tailscale usage is the Hermes Webapp URL you pass to `hermes-cortex connect` (`http://127.0.0.1:9120` locally, or `http://<HERMES-IP>:9120` over LAN/Tailscale).
3. **Storage & safety:**
   - Human-readable Markdown files with YAML frontmatter in `$HERMES_HOME/cortex/vault/` (Git-tracked) + rebuildable SQLite FTS5 index (`index.db`).
   - Optional local semantic search if you set `CORTEX_TEI_URL` (e.g. a local Hugging Face TEI embeddings endpoint).
   - Automatic secret redaction for API keys, Bearer tokens, passwords, and private keys before writing to disk.

---

## Requirements

- Hermes Agent `v1.1+` with the Hermes Webapp enabled (`webapp.enabled: true`)
- Python 3.12+ and [`uv`](https://docs.astral.sh/uv/) on any workstation/notebook where you want to connect external AI tools

If you don't have `uv` installed yet:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

---

## Installation (Universal 2-Step Setup)

### Step 1 — Install the plugin inside Hermes

#### On the same machine where Hermes is installed (PC / Linux server)

```bash
uv tool install git+https://github.com/Skedar/hermes-cortex.git
hermes-cortex install-plugin --connect-local
```

This copies the plugin into `~/.hermes/plugins/hermes-cortex/`, enables `hermes-cortex` in `config.yaml` (and all profiles), provisions `HERMES_DASHBOARD_SESSION_TOKEN` in `~/.hermes/.env` if missing, and connects your local AI tools to `http://127.0.0.1:9120`.

*(If you run a local TEI embeddings server, pass `--tei-url http://127.0.0.1:8080`. If your Hermes Webapp runs on another port or address, pass `--webapp-url http://127.0.0.1:9120`.)*

#### On a remote Hermes server (e.g. TrueNAS SCALE / homelab)

1. Copy `hermes_plugin/hermes_cortex/` into your Hermes data directory at `<HERMES_HOME>/plugins/hermes-cortex/`.
2. Enable `hermes-cortex` under `plugins.enabled` in `<HERMES_HOME>/config.yaml` (and any profile configs you want to share memory).
3. Ensure `HERMES_DASHBOARD_SESSION_TOKEN` is set in `<HERMES_HOME>/.env` (generate one with `openssl rand -base64 36`).
4. Restart Hermes so the gateway loads the plugin and mounts the **Cortex** tab at `http://<SERVER-IP>:9120/cortex`.

---

### Step 2 — Connect your external AI tools (same PC, Notebook on LAN, or Tailscale)

On your workstation or notebook:

1. Install the CLI:

   ```bash
   uv tool install git+https://github.com/Skedar/hermes-cortex.git
   ```

2. Connect all detected AI tools (Antigravity, Claude Code, Codex, OpenCode, Cursor, Pi) + `~/.agents/AGENTS.md` to your Hermes Webapp:

   - **Same PC:**
     ```bash
     hermes-cortex connect \
       --hub-url http://127.0.0.1:9120 \
       --token PASTE_YOUR_HERMES_DASHBOARD_SESSION_TOKEN
     ```
   - **Notebook on LAN or Tailscale:**
     ```bash
     hermes-cortex connect \
       --hub-url http://192.168.1.50:9120 \
       --token PASTE_YOUR_HERMES_DASHBOARD_SESSION_TOKEN
     ```

3. Verify the connection:

   ```bash
   hermes-cortex health
   ```

4. Open the **Cortex** tab inside your Hermes Webapp (`http://<HERMES-HOST>:9120/cortex`) to browse, search, filter, save memories, and create handoffs directly from the browser.

> To update the CLI later, run:
> ```bash
> uv tool install --force git+https://github.com/Skedar/hermes-cortex.git
> ```

---

## Day-to-Day Usage

### Inside Hermes Agent
Every enabled profile gets native in-process tools automatically:
- `cortex_search` — search shared memories from Hermes and external AI tools
- `cortex_recent` — read recent memories and handoffs
- `cortex_save` — save a decision, fact, preference, or procedure
- `cortex_handoff` — leave a structured handoff for Antigravity, Claude Code, Codex, etc.
- `cortex_get` / `cortex_stats` — fetch by ID or view vault counts

### Inside External AI Tools (MCP)
After `hermes-cortex connect`, every configured AI tool exposes:

| MCP Tool | Purpose |
| :--- | :--- |
| `memory_search` | Search shared memories by topic, project, kind, or source |
| `memory_recent` | List the latest memories and handoffs before starting work |
| `memory_save` | Record a decision, fact, preference, or procedure |
| `memory_handoff` | Leave a structured summary (completed items, files touched, next steps) for Hermes |
| `memory_get` | Read a specific memory by ID |
| `memory_stats` | View counts by source, project, and kind |

### Terminal CLI

```bash
# Check Hermes Webapp Cortex plugin status and counts
hermes-cortex health

# Search shared memories from any terminal
hermes-cortex search "database migration" --project myapp

# Save a memory manually
hermes-cortex save \
  --title "API rate limit decision" \
  --content "Keep public endpoints at 60 req/min per IP." \
  --kind decision \
  --project myapp \
  --tags "api,security"

# Print copy-paste MCP config snippets for any custom client
hermes-cortex mcp-snippet
```

---

## Environment Variables

### Inside Hermes (`<HERMES_HOME>/.env`)

| Variable | Default | Description |
| :--- | :--- | :--- |
| `HERMES_DASHBOARD_SESSION_TOKEN` | *(required for external tools)* | Shared Bearer token used by Hermes Webapp's built-in `session-token` auth provider |
| `CORTEX_DATA_DIR` | `<HERMES_HOME>/cortex` | Shared directory for `vault/` (Markdown + Git) and `index.db` (SQLite FTS5) |
| `CORTEX_TEI_URL` | *(empty)* | Optional local TEI embeddings endpoint for hybrid semantic search |
| `CORTEX_GIT_ENABLED` | `true` | Automatically commit every memory write in `vault/` |
| `CORTEX_REDACT_SECRETS` | `true` | Scrub common API keys, tokens, and private keys before saving |

### On External Workstations (`~/.config/hermes-cortex/env`)

| Variable | Description |
| :--- | :--- |
| `CORTEX_HUB_URL` | Your Hermes Webapp URL (e.g. `http://127.0.0.1:9120` or `http://192.168.1.50:9120`) |
| `CORTEX_AUTH_TOKEN` | Matching `HERMES_DASHBOARD_SESSION_TOKEN` |

## Development

```bash
git clone https://github.com/Skedar/hermes-cortex.git
cd hermes-cortex
uv sync
uv run pytest -v
```

## Author & License

Created by **Luis "Skedar" Rizzi** — [github.com/Skedar/hermes-cortex](https://github.com/Skedar/hermes-cortex)  
Licensed under the [MIT License](LICENSE).
