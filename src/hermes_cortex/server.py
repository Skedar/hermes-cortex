"""FastAPI + Streamable HTTP MCP Hub server + minimalist Web UI for hermes-cortex."""
from __future__ import annotations

from contextlib import asynccontextmanager
import hmac
import logging
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from mcp.server.mcpserver import MCPServer

from hermes_cortex import __version__
from hermes_cortex.config import CortexSettings
from hermes_cortex.models import HandoffCreate, MemoryCreate, MemoryKind, SearchQuery
from hermes_cortex.service import CortexService

logger = logging.getLogger(__name__)


def _token_matches(provided: str, expected: str) -> bool:
    return bool(provided and expected and hmac.compare_digest(provided, expected))


def _extract_bearer(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.headers.get("x-cortex-token", "").strip()


def build_mcp_server(service: CortexService) -> MCPServer:
    """Create the MCPServer (MCP SDK v2) instance exposing universal cross-agent memory tools."""
    mcp = MCPServer(
        name="hermes-cortex",
        version=__version__,
        instructions=(
            "Hermes Cortex is the shared long-term memory and handoff hub bridging Hermes Agent "
            "and external AI harnesses (Omarchy, Antigravity, CLIs, IDEs). Search before starting "
            "project work and save architectural decisions, verified facts, or handoffs when finishing."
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
        """Hybrid search (SQLite FTS5 + local TEI embeddings) across shared Hermes and external AI memories."""
        sq = SearchQuery(
            query=query,
            project=project or None,
            kind=kind or None,  # type: ignore[arg-type]
            source_prefix=source_prefix or None,
            exclude_source_prefix=exclude_source_prefix or None,
            limit=max(1, min(limit, 50)),
        )
        hits = service.search(sq)
        return {
            "count": len(hits),
            "hits": [
                {
                    "id": h.memory.id,
                    "title": h.memory.title,
                    "kind": h.memory.kind,
                    "project": h.memory.project,
                    "source": h.memory.source,
                    "tags": h.memory.tags,
                    "importance": h.memory.importance,
                    "updated_at": h.memory.updated_at,
                    "score": h.score,
                    "content": h.memory.content,
                }
                for h in hits
            ],
        }

    @mcp.tool()
    def memory_save(
        title: str,
        content: str,
        kind: str = "fact",
        project: str = "global",
        source: str = "omarchy:external",
        tags: list[str] | None = None,
        importance: int = 3,
        supersedes: str = "",
    ) -> dict[str, Any]:
        """Save a verified fact, decision, preference, procedure, or episode into shared Hermes Cortex."""
        payload = MemoryCreate(
            title=title,
            content=content,
            kind=kind,  # type: ignore[arg-type]
            project=project,
            source=source,
            tags=tags or [],
            importance=importance,
            supersedes=supersedes or None,
        )
        rec, created = service.save(payload)
        return {
            "created": created,
            "id": rec.id,
            "project": rec.project,
            "kind": rec.kind,
            "source": rec.source,
            "vault_path": rec.vault_path,
            "redacted_count": rec.redacted_count,
        }

    @mcp.tool()
    def memory_handoff(
        project: str,
        from_agent: str,
        summary: str,
        to_agent: str = "hermes:default",
        completed: list[str] | None = None,
        next_steps: list[str] | None = None,
        blockers: list[str] | None = None,
        files_touched: list[str] | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        """Create a structured handoff between Hermes Agent and any external AI harness so work continues seamlessly."""
        payload = HandoffCreate(
            project=project,
            from_agent=from_agent,
            to_agent=to_agent,
            summary=summary,
            completed=completed or [],
            next_steps=next_steps or [],
            blockers=blockers or [],
            files_touched=files_touched or [],
            tags=tags or [],
        )
        rec, created = service.create_handoff(payload)
        return {
            "created": created,
            "id": rec.id,
            "title": rec.title,
            "project": rec.project,
            "vault_path": rec.vault_path,
        }

    @mcp.tool()
    def memory_recent(
        project: str = "",
        kind: str = "",
        source_prefix: str = "",
        exclude_source_prefix: str = "",
        limit: int = 12,
    ) -> dict[str, Any]:
        """List the most recent active memories or handoffs (optionally filtered by project, kind, or origin)."""
        items = service.recent(
            project=project or None,
            kind=kind or None,
            source_prefix=source_prefix or None,
            exclude_source_prefix=exclude_source_prefix or None,
            limit=max(1, min(limit, 50)),
        )
        return {
            "count": len(items),
            "items": [
                {
                    "id": r.id,
                    "title": r.title,
                    "kind": r.kind,
                    "project": r.project,
                    "source": r.source,
                    "tags": r.tags,
                    "importance": r.importance,
                    "updated_at": r.updated_at,
                    "content": r.content,
                }
                for r in items
            ],
        }

    @mcp.tool()
    def memory_get(memory_id: str) -> dict[str, Any]:
        """Fetch a single memory record by exact ID."""
        rec = service.get(memory_id)
        if rec is None:
            return {"found": False, "id": memory_id}
        return {"found": True, "memory": rec.model_dump()}

    @mcp.tool()
    def memory_stats() -> dict[str, Any]:
        """Return Cortex inventory statistics: counts by source, kind, projects, and embedding status."""
        return service.stats()

    return mcp


_WEB_UI_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>Hermes Cortex — Shared Memory Hub</title>
<style>
  :root { --bg:#0d1117; --card:#161b22; --border:#30363d; --fg:#e6edf3; --muted:#8b949e; --accent:#58a6ff; --ok:#3fb950; --warn:#d29922; }
  * { box-sizing:border-box; }
  body { margin:0; font-family:ui-monospace,SFMono-Regular,Menlo,monospace; background:var(--bg); color:var(--fg); padding:24px; }
  header { display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:12px; border-bottom:1px solid var(--border); padding-bottom:16px; margin-bottom:20px; }
  h1 { margin:0; font-size:20px; color:var(--accent); }
  .pill { background:var(--card); border:1px solid var(--border); border-radius:999px; padding:4px 12px; font-size:12px; color:var(--muted); }
  .controls { display:flex; flex-wrap:wrap; gap:8px; margin-bottom:18px; }
  input, select, button { background:var(--card); color:var(--fg); border:1px solid var(--border); border-radius:6px; padding:8px 12px; font-family:inherit; font-size:13px; }
  input[type="search"] { flex:1; min-width:240px; }
  button { cursor:pointer; background:#21262d; }
  button:hover { border-color:var(--accent); }
  .grid { display:grid; gap:12px; }
  .card { background:var(--card); border:1px solid var(--border); border-radius:8px; padding:14px 16px; }
  .card-head { display:flex; flex-wrap:wrap; justify-content:space-between; gap:8px; margin-bottom:8px; }
  .title { font-weight:700; color:#fff; font-size:14px; }
  .meta { font-size:11px; color:var(--muted); display:flex; flex-wrap:wrap; gap:8px; }
  .badge { padding:2px 7px; border-radius:4px; border:1px solid var(--border); font-size:11px; }
  .b-hermes { color:#79c0ff; border-color:#1f6feb; }
  .b-omarchy { color:#7ee787; border-color:#238636; }
  .b-handoff { color:#f2cc60; border-color:#9e6a03; }
  pre { white-space:pre-wrap; word-break:break-word; margin:8px 0 0; font-size:12.5px; line-height:1.5; color:#c9d1d9; }
</style>
</head>
<body>
<header>
  <div>
    <h1>☤ Hermes Cortex</h1>
    <div style="font-size:12px;color:var(--muted);margin-top:4px;">Universal bidirectional memory hub — Hermes Agent ⇄ External AI Harnesses</div>
  </div>
  <div id="stats" class="pill">Loading...</div>
</header>

<div class="controls">
  <input id="token" type="password" placeholder="Bearer token (stored locally)" style="width:220px;" />
  <input id="q" type="search" placeholder="Search memories across Hermes & Omarchy..." />
  <select id="kind">
    <option value="">All kinds</option>
    <option value="handoff">handoff</option>
    <option value="decision">decision</option>
    <option value="fact">fact</option>
    <option value="preference">preference</option>
    <option value="procedure">procedure</option>
    <option value="episode">episode</option>
  </select>
  <input id="project" placeholder="Project slug (optional)" style="width:170px;" />
  <button id="go">Search / Refresh</button>
</div>

<div id="list" class="grid"></div>

<script>
const tokEl = document.getElementById('token');
tokEl.value = localStorage.getItem('cortex_token') || '';
tokEl.addEventListener('change', () => localStorage.setItem('cortex_token', tokEl.value.trim()));

async function api(path) {
  const headers = {};
  const t = tokEl.value.trim();
  if (t) headers['Authorization'] = 'Bearer ' + t;
  const r = await fetch(path, { headers });
  if (!r.ok) throw new Error('HTTP ' + r.status + ': ' + await r.text());
  return r.json();
}

function esc(s) {
  return String(s).replace(/[&<>]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
}

function render(items) {
  const el = document.getElementById('list');
  if (!items.length) { el.innerHTML = '<div class="card">No memories found.</div>'; return; }
  el.innerHTML = items.map(it => {
    const m = it.memory || it;
    const srcCls = m.source.startsWith('hermes') ? 'b-hermes' : 'b-omarchy';
    const kindCls = m.kind === 'handoff' ? 'b-handoff' : '';
    const score = it.score !== undefined ? `<span class="badge">score ${it.score.toFixed(4)}</span>` : '';
    return `<div class="card">
      <div class="card-head">
        <div class="title">${esc(m.title)}</div>
        <div class="meta">
          <span class="badge ${srcCls}">${esc(m.source)}</span>
          <span class="badge ${kindCls}">${esc(m.kind)}</span>
          <span class="badge">${esc(m.project)}</span>
          ${score}
          <span>${esc(m.updated_at)}</span>
        </div>
      </div>
      <pre>${esc(m.content)}</pre>
    </div>`;
  }).join('');
}

async function refresh() {
  try {
    const st = await api('/api/v1/stats');
    document.getElementById('stats').textContent =
      `${st.active} active · ${st.embedded} embedded · ${st.projects.length} projects`;
    const q = document.getElementById('q').value.trim();
    const kind = document.getElementById('kind').value;
    const project = document.getElementById('project').value.trim();
    const params = new URLSearchParams({ limit: '30' });
    if (kind) params.set('kind', kind);
    if (project) params.set('project', project);
    if (q) {
      params.set('q', q);
      const res = await api('/api/v1/search?' + params.toString());
      render(res.hits || []);
    } else {
      const res = await api('/api/v1/memories?' + params.toString());
      render(res.items || []);
    }
  } catch (e) {
    document.getElementById('list').innerHTML = `<div class="card" style="color:var(--warn)">${esc(e.message)}</div>`;
  }
}

document.getElementById('go').addEventListener('click', refresh);
document.getElementById('q').addEventListener('keydown', e => { if (e.key === 'Enter') refresh(); });
refresh();
</script>
</body>
</html>
"""


def create_app(settings: CortexSettings | None = None, *, service: CortexService | None = None) -> FastAPI:
    cfg = settings or CortexSettings.from_env()
    svc = service or CortexService(cfg)
    mcp_server = build_mcp_server(svc)
    mcp_asgi = mcp_server.streamable_http_app(
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=True,
        host=cfg.host,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        async with mcp_server.session_manager.run():
            yield
        svc.close()

    app = FastAPI(title="Hermes Cortex", version=__version__, lifespan=lifespan)
    app.state.cortex_service = svc
    app.state.cortex_settings = cfg

    @app.middleware("http")
    async def bearer_gate(request: Request, call_next):
        path = request.url.path
        if cfg.auth_token and (path.startswith("/api/") or path.startswith("/mcp")):
            provided = _extract_bearer(request)
            if not _token_matches(provided, cfg.auth_token):
                return JSONResponse({"error": "unauthorized"}, status_code=401)
        return await call_next(request)

    def get_svc() -> CortexService:
        return svc

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "hermes-cortex",
            "version": __version__,
            "embeddings_enabled": svc.embedder.enabled,
            "auth_required": bool(cfg.auth_token),
        }

    @app.get("/", response_class=HTMLResponse)
    def index_page() -> str:
        return _WEB_UI_HTML

    @app.get("/api/v1/stats")
    def api_stats(s: CortexService = Depends(get_svc)) -> dict[str, Any]:
        return s.stats()

    @app.post("/api/v1/memories", status_code=201)
    def api_save_memory(payload: MemoryCreate, s: CortexService = Depends(get_svc)) -> dict[str, Any]:
        rec, created = s.save(payload)
        return {"created": created, "memory": rec.model_dump()}

    @app.post("/api/v1/handoffs", status_code=201)
    def api_create_handoff(payload: HandoffCreate, s: CortexService = Depends(get_svc)) -> dict[str, Any]:
        rec, created = s.create_handoff(payload)
        return {"created": created, "memory": rec.model_dump()}

    @app.get("/api/v1/memories")
    def api_list_memories(
        project: str | None = None,
        kind: MemoryKind | None = None,
        source_prefix: str | None = None,
        exclude_source_prefix: str | None = None,
        since: str | None = None,
        include_superseded: bool = False,
        limit: int = Query(default=20, ge=1, le=100),
        s: CortexService = Depends(get_svc),
    ) -> dict[str, Any]:
        items = s.recent(
            project=project,
            kind=kind,
            source_prefix=source_prefix,
            exclude_source_prefix=exclude_source_prefix,
            since=since,
            include_superseded=include_superseded,
            limit=limit,
        )
        return {"count": len(items), "items": [r.model_dump() for r in items]}

    @app.get("/api/v1/memories/{memory_id}")
    def api_get_memory(memory_id: str, s: CortexService = Depends(get_svc)) -> dict[str, Any]:
        rec = s.get(memory_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="memory not found")
        return {"memory": rec.model_dump()}

    @app.get("/api/v1/search")
    def api_search_get(
        q: str = Query(..., min_length=1, max_length=1000),
        project: str | None = None,
        kind: MemoryKind | None = None,
        source_prefix: str | None = None,
        exclude_source_prefix: str | None = None,
        include_superseded: bool = False,
        limit: int = Query(default=8, ge=1, le=50),
        s: CortexService = Depends(get_svc),
    ) -> dict[str, Any]:
        hits = s.search(
            SearchQuery(
                query=q,
                project=project,
                kind=kind,
                source_prefix=source_prefix,
                exclude_source_prefix=exclude_source_prefix,
                include_superseded=include_superseded,
                limit=limit,
            )
        )
        return {"count": len(hits), "hits": [h.model_dump() for h in hits]}

    @app.post("/api/v1/search")
    def api_search_post(payload: SearchQuery, s: CortexService = Depends(get_svc)) -> dict[str, Any]:
        hits = s.search(payload)
        return {"count": len(hits), "hits": [h.model_dump() for h in hits]}

    @app.post("/api/v1/reindex")
    def api_reindex(s: CortexService = Depends(get_svc)) -> dict[str, int]:
        return s.reindex_from_vault()

    # Mount Streamable HTTP MCP at /mcp (FastMCP exposes its route at /mcp internally)
    app.mount("/", mcp_asgi)
    return app
