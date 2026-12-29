"""Self-contained Cortex storage, search, redaction, and embeddings engine for the Hermes plugin.

Zero third-party dependencies beyond PyYAML (already bundled with Hermes Agent) so it never
conflicts with Hermes's uv.lock. Safe for concurrent multi-profile / Webapp access via SQLite WAL.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import struct
import subprocess
import threading
from typing import Any
import urllib.request
import uuid

import yaml

# --- Secret Redaction --------------------------------------------------------

_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"), "[REDACTED:PRIVATE_KEY]"),
    (re.compile(r"\b(?:sk|rk|pk)-(?:proj-|live-|test-)?[A-Za-z0-9_-]{20,}\b"), "[REDACTED:API_KEY]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"), "[REDACTED:GITHUB_TOKEN]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"), "[REDACTED:GOOGLE_API_KEY]"),
    (re.compile(r"\b(?:xoxb|xoxp|xoxa|xoxr)-[A-Za-z0-9-]{16,}\b"), "[REDACTED:SLACK_TOKEN]"),
    (re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{35}\b"), "[REDACTED:TELEGRAM_BOT_TOKEN]"),
    (re.compile(r"(?i)(Authorization\s*:\s*Bearer\s+)([A-Za-z0-9._~+/=-]{16,})"), r"\1[REDACTED:BEARER]"),
    (re.compile(r"(?i)\b([A-Z0-9_]*(?:API_KEY|SECRET|TOKEN|PASSWORD|PASSWD|PRIVATE_KEY)[A-Z0-9_]*\s*[=:]\s*)([^\s'\"`#]{12,})"), r"\1[REDACTED:SECRET]"),
]

_PLACEHOLDER_RE = re.compile(r"^\$\{[A-Za-z0-9_]+\}$")


def redact_text(text: str) -> tuple[str, int]:
    if not text:
        return text, 0
    total = 0
    out = text
    for pat, repl in _SECRET_PATTERNS:
        def _sub(m: re.Match[str], r: str = repl) -> str:
            nonlocal total
            if m.lastindex and m.lastindex >= 2:
                val = m.group(2)
                if _PLACEHOLDER_RE.match(val) or val.startswith("[REDACTED:"):
                    return m.group(0)
                total += 1
                return f"{m.group(1)}{r.split('\\1', 1)[-1]}"
            if m.group(0).startswith("[REDACTED:"):
                return m.group(0)
            total += 1
            return r
        out = pat.sub(_sub, out)
    return out, total


# --- Helpers -----------------------------------------------------------------

def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def generate_memory_id() -> str:
    ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    return f"mem_{ts}_{uuid.uuid4().hex[:8]}"


def compute_content_hash(kind: str, project: str, title: str, content: str) -> str:
    norm = f"{kind.strip().lower()}|{project.strip().lower()}|{title.strip()}|{content.strip()}"
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def _slug(value: str, max_len: int = 48) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "-", value.strip().lower()).strip("-")
    return (s or "item")[:max_len]


def resolve_hermes_root() -> Path:
    """Resolve the shared Hermes root directory (unwrapping `<root>/profiles/<name>`)."""
    raw = os.environ.get("HERMES_HOME", "").strip()
    if raw:
        p = Path(raw).expanduser().resolve()
    else:
        p = (Path.home() / ".hermes").resolve()
    if p.parent.name == "profiles":
        return p.parent.parent
    return p


def current_profile_name() -> str:
    raw = os.environ.get("HERMES_HOME", "").strip()
    if raw:
        p = Path(raw).expanduser().resolve()
        if p.parent.name == "profiles":
            return p.name
    return "default"


def _read_dotenv(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    try:
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip()
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return out


def resolve_cortex_config() -> dict[str, Any]:
    root = resolve_hermes_root()
    dotenv = _read_dotenv(root / ".env")

    def _get(key: str, default: str = "") -> str:
        return (os.environ.get(key) or dotenv.get(key) or default).strip()

    data_dir_raw = _get("CORTEX_DATA_DIR")
    data_dir = Path(data_dir_raw).expanduser().resolve() if data_dir_raw else (root / "cortex")
    return {
        "data_dir": data_dir,
        "vault_dir": data_dir / "vault",
        "index_path": data_dir / "index.db",
        "tei_url": _get("CORTEX_TEI_URL").rstrip("/"),
        "tei_timeout": float(_get("CORTEX_TEI_TIMEOUT", "4.0") or "4.0"),
        "git_enabled": _get("CORTEX_GIT_ENABLED", "true").lower() not in ("0", "false", "no"),
        "redact_secrets": _get("CORTEX_REDACT_SECRETS", "true").lower() not in ("0", "false", "no"),
        "max_content_chars": int(_get("CORTEX_MAX_CONTENT_CHARS", "16000") or "16000"),
    }


# --- Optional TEI Embeddings (stdlib urllib) ---------------------------------

def _tei_embed(tei_url: str, texts: list[str], *, kind: str = "passage", timeout: float = 4.0) -> list[list[float]] | None:
    if not tei_url or not texts:
        return None
    prefix = "query: " if kind == "query" else "passage: "
    payload = json.dumps({"inputs": [f"{prefix}{t[:1800]}" for t in texts], "truncate": True}).encode("utf-8")
    req = urllib.request.Request(
        f"{tei_url}/embed",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if isinstance(data, list) and data and isinstance(data[0], list):
            return [[float(x) for x in vec] for vec in data]
    except Exception:
        return None
    return None


def _pack_vec(vec: list[float]) -> bytes:
    return struct.pack(f"<{len(vec)}f", *vec)


def _unpack_vec(blob: bytes) -> list[float]:
    n = len(blob) // 4
    return list(struct.unpack(f"<{n}f", blob))


def _cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na > 0.0 and nb > 0.0 else 0.0


# --- Core Engine -------------------------------------------------------------

_SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA busy_timeout=5000;

CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    kind TEXT NOT NULL,
    project TEXT NOT NULL,
    source TEXT NOT NULL,
    origin_id TEXT,
    tags_json TEXT NOT NULL,
    importance INTEGER NOT NULL,
    supersedes TEXT,
    superseded_by TEXT,
    content_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    vault_path TEXT NOT NULL,
    redacted_count INTEGER NOT NULL DEFAULT 0,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_memories_hash ON memories(content_hash);
CREATE INDEX IF NOT EXISTS idx_memories_project ON memories(project, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_memories_source ON memories(source, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_memories_kind ON memories(kind, updated_at DESC);

CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    id UNINDEXED,
    title,
    content,
    tags,
    project,
    source,
    tokenize='unicode61 remove_diacritics 2'
);

CREATE TABLE IF NOT EXISTS embeddings (
    memory_id TEXT PRIMARY KEY REFERENCES memories(id) ON DELETE CASCADE,
    dim INTEGER NOT NULL,
    vector BLOB NOT NULL,
    updated_at TEXT NOT NULL
);
"""

_FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---\n?(.*)$", re.DOTALL)


class CortexEngine:
    """Thread-safe, multi-process-safe Markdown+Git vault + SQLite FTS5 + optional TEI engine."""

    def __init__(self, cfg: dict[str, Any] | None = None) -> None:
        self.cfg = cfg or resolve_cortex_config()
        self.vault_dir: Path = Path(self.cfg["vault_dir"])
        self.index_path: Path = Path(self.cfg["index_path"])
        self.tei_url: str = str(self.cfg.get("tei_url") or "").rstrip("/")
        self.tei_timeout: float = float(self.cfg.get("tei_timeout", 4.0))
        self.git_enabled: bool = bool(self.cfg.get("git_enabled", True))
        self.redact_secrets: bool = bool(self.cfg.get("redact_secrets", True))
        self.max_content_chars: int = int(self.cfg.get("max_content_chars", 16000))
        self._lock = threading.RLock()

        self.vault_dir.mkdir(parents=True, exist_ok=True)
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        if self.git_enabled:
            self._ensure_git_repo()
        with self._connect() as conn:
            conn.executescript(_SCHEMA_SQL)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.index_path), timeout=10.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _git(self, *args: str) -> bool:
        try:
            res = subprocess.run(
                ["git", "-c", f"safe.directory={self.vault_dir}", "-C", str(self.vault_dir), *args],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            return res.returncode == 0
        except Exception:
            return False

    def _ensure_git_repo(self) -> None:
        if not (self.vault_dir / ".git").exists():
            if not self._git("init", "-q"):
                self.git_enabled = False
                return
            self._git("config", "user.name", "Hermes Cortex")
            self._git("config", "user.email", "cortex@hermes.local")
            readme = self.vault_dir / "README.md"
            if not readme.exists():
                readme.write_text("# Hermes Cortex Vault\n\nShared memory files managed by Hermes Cortex.\n", encoding="utf-8")
            self._git("add", "-A")
            self._git("commit", "-q", "-m", "cortex: initialize vault")

    def _record_rel_path(self, rec: dict[str, Any]) -> Path:
        if rec.get("vault_path"):
            return Path(rec["vault_path"])
        return Path("projects") / _slug(rec["project"]) / _slug(rec["kind"]) / f"{rec['id']}_{_slug(rec['title'], 36)}.md"

    def _write_markdown(self, rec: dict[str, Any], commit_msg: str | None = None) -> dict[str, Any]:
        rel = self._record_rel_path(rec)
        rec = dict(rec)
        rec["vault_path"] = rel.as_posix()
        full = self.vault_dir / rel
        full.parent.mkdir(parents=True, exist_ok=True)

        fm = {
            "id": rec["id"],
            "title": rec["title"],
            "kind": rec["kind"],
            "project": rec["project"],
            "source": rec["source"],
            "origin_id": rec.get("origin_id"),
            "tags": rec.get("tags") or [],
            "importance": rec.get("importance", 3),
            "supersedes": rec.get("supersedes"),
            "superseded_by": rec.get("superseded_by"),
            "content_hash": rec["content_hash"],
            "created_at": rec["created_at"],
            "updated_at": rec["updated_at"],
            "redacted_count": rec.get("redacted_count", 0),
            "metadata": rec.get("metadata") or {},
        }
        yaml_str = yaml.safe_dump(fm, sort_keys=False, allow_unicode=True).strip()
        body = f"---\n{yaml_str}\n---\n\n{rec['content'].rstrip()}\n"
        tmp = full.with_suffix(".md.tmp")
        tmp.write_text(body, encoding="utf-8")
        os.replace(tmp, full)

        if self.git_enabled:
            self._git("add", rel.as_posix())
            self._git("commit", "-q", "-m", commit_msg or f"cortex({rec['kind']}): {rec['title'][:60]} [{rec['source']}]")
        return rec

    def _parse_markdown(self, path: Path) -> dict[str, Any] | None:
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError:
            return None
        m = _FRONTMATTER_RE.match(raw)
        if not m:
            return None
        try:
            fm = yaml.safe_load(m.group(1)) or {}
        except yaml.YAMLError:
            return None
        if not isinstance(fm, dict) or not fm.get("id"):
            return None
        rel = path.relative_to(self.vault_dir).as_posix()
        return {
            "id": str(fm["id"]),
            "title": str(fm.get("title") or "Untitled"),
            "content": m.group(2).strip(),
            "kind": str(fm.get("kind") or "fact"),
            "project": str(fm.get("project") or "global"),
            "source": str(fm.get("source") or "unknown"),
            "origin_id": fm.get("origin_id"),
            "tags": list(fm.get("tags") or []),
            "importance": int(fm.get("importance") or 3),
            "supersedes": fm.get("supersedes"),
            "superseded_by": fm.get("superseded_by"),
            "content_hash": str(fm.get("content_hash") or ""),
            "created_at": str(fm.get("created_at") or utc_now_iso()),
            "updated_at": str(fm.get("updated_at") or utc_now_iso()),
            "vault_path": rel,
            "redacted_count": int(fm.get("redacted_count") or 0),
            "metadata": dict(fm.get("metadata") or {}),
        }

    def _row_to_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "title": row["title"],
            "content": row["content"],
            "kind": row["kind"],
            "project": row["project"],
            "source": row["source"],
            "origin_id": row["origin_id"],
            "tags": json.loads(row["tags_json"]),
            "importance": row["importance"],
            "supersedes": row["supersedes"],
            "superseded_by": row["superseded_by"],
            "content_hash": row["content_hash"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "vault_path": row["vault_path"],
            "redacted_count": row["redacted_count"],
            "metadata": json.loads(row["metadata_json"]),
        }

    def _upsert_index(self, conn: sqlite3.Connection, rec: dict[str, Any], embedding: list[float] | None = None) -> None:
        conn.execute(
            """
            INSERT INTO memories (
                id, title, content, kind, project, source, origin_id, tags_json,
                importance, supersedes, superseded_by, content_hash, created_at,
                updated_at, vault_path, redacted_count, metadata_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                title=excluded.title, content=excluded.content, kind=excluded.kind,
                project=excluded.project, source=excluded.source, origin_id=excluded.origin_id,
                tags_json=excluded.tags_json, importance=excluded.importance,
                supersedes=excluded.supersedes, superseded_by=excluded.superseded_by,
                content_hash=excluded.content_hash, updated_at=excluded.updated_at,
                vault_path=excluded.vault_path, redacted_count=excluded.redacted_count,
                metadata_json=excluded.metadata_json
            """,
            (
                rec["id"], rec["title"], rec["content"], rec["kind"], rec["project"],
                rec["source"], rec.get("origin_id"), json.dumps(rec.get("tags") or [], ensure_ascii=False),
                int(rec.get("importance", 3)), rec.get("supersedes"), rec.get("superseded_by"),
                rec["content_hash"], rec["created_at"], rec["updated_at"], rec["vault_path"],
                int(rec.get("redacted_count", 0)), json.dumps(rec.get("metadata") or {}, ensure_ascii=False),
            ),
        )
        conn.execute("DELETE FROM memories_fts WHERE id = ?", (rec["id"],))
        conn.execute(
            "INSERT INTO memories_fts (id, title, content, tags, project, source) VALUES (?, ?, ?, ?, ?, ?)",
            (rec["id"], rec["title"], rec["content"], " ".join(rec.get("tags") or []), rec["project"], rec["source"]),
        )
        if embedding is not None:
            conn.execute(
                """
                INSERT INTO embeddings (memory_id, dim, vector, updated_at) VALUES (?, ?, ?, ?)
                ON CONFLICT(memory_id) DO UPDATE SET dim=excluded.dim, vector=excluded.vector, updated_at=excluded.updated_at
                """,
                (rec["id"], len(embedding), _pack_vec(embedding), rec["updated_at"]),
            )

    def save(
        self,
        *,
        title: str,
        content: str,
        kind: str = "fact",
        project: str = "global",
        source: str = "hermes:default",
        origin_id: str | None = None,
        tags: list[str] | None = None,
        importance: int = 3,
        supersedes: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        title = title.strip()
        content = content.strip()[: self.max_content_chars]
        kind = (kind or "fact").strip().lower()
        project = (project or "global").strip() or "global"
        source = (source or "hermes:default").strip() or "hermes:default"
        clean_tags = list(dict.fromkeys(str(t).strip().lower() for t in (tags or []) if str(t).strip()))
        imp = max(1, min(5, int(importance)))

        redacted_count = 0
        if self.redact_secrets:
            title, r1 = redact_text(title)
            content, r2 = redact_text(content)
            redacted_count = r1 + r2

        content_hash = compute_content_hash(kind, project, title, content)

        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT * FROM memories WHERE content_hash = ? AND superseded_by IS NULL LIMIT 1",
                    (content_hash,),
                ).fetchone()
                if row is not None:
                    return self._row_to_dict(row), False

                now = utc_now_iso()
                rec: dict[str, Any] = {
                    "id": generate_memory_id(),
                    "title": title,
                    "content": content,
                    "kind": kind,
                    "project": project,
                    "source": source,
                    "origin_id": origin_id,
                    "tags": clean_tags,
                    "importance": imp,
                    "supersedes": supersedes,
                    "superseded_by": None,
                    "content_hash": content_hash,
                    "created_at": now,
                    "updated_at": now,
                    "vault_path": "",
                    "redacted_count": redacted_count,
                    "metadata": dict(metadata or {}),
                }

                if supersedes:
                    old_row = conn.execute("SELECT * FROM memories WHERE id = ?", (supersedes,)).fetchone()
                    if old_row is not None and old_row["superseded_by"] is None:
                        old = self._row_to_dict(old_row)
                        old["superseded_by"] = rec["id"]
                        old["updated_at"] = now
                        old_written = self._write_markdown(old, commit_msg=f"cortex(supersede): {old['id']} -> {rec['id']}")
                        self._upsert_index(conn, old_written)

                written = self._write_markdown(rec)
                vec = None
                if self.tei_url:
                    vecs = _tei_embed(self.tei_url, [f"{written['title']}\n{written['content']}"], kind="passage", timeout=self.tei_timeout)
                    if vecs:
                        vec = vecs[0]
                self._upsert_index(conn, written, embedding=vec)
                conn.commit()
                return written, True

    def create_handoff(
        self,
        *,
        project: str,
        summary: str,
        from_agent: str,
        to_agent: str = "any",
        completed: list[str] | None = None,
        next_steps: list[str] | None = None,
        blockers: list[str] | None = None,
        files_touched: list[str] | None = None,
        tags: list[str] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        sections = [
            f"**From:** `{from_agent}`  \n**To:** `{to_agent}`",
            f"\n## Summary\n{summary.strip()}",
        ]
        if completed:
            sections.append("\n## Completed\n" + "\n".join(f"- {item}" for item in completed))
        if next_steps:
            sections.append("\n## Next Steps\n" + "\n".join(f"- {item}" for item in next_steps))
        if blockers:
            sections.append("\n## Blockers / Risks\n" + "\n".join(f"- {item}" for item in blockers))
        if files_touched:
            sections.append("\n## Files Touched\n" + "\n".join(f"- `{item}`" for item in files_touched))

        return self.save(
            title=f"Handoff [{project}]: {from_agent} -> {to_agent}",
            content="\n".join(sections),
            kind="handoff",
            project=project,
            source=from_agent,
            tags=[*(tags or []), "handoff"],
            importance=4,
            metadata={"from_agent": from_agent, "to_agent": to_agent, "files_touched": files_touched or []},
        )

    def get(self, memory_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
            return self._row_to_dict(row) if row else None

    def _build_filters(
        self,
        *,
        project: str | None = None,
        kind: str | None = None,
        source_prefix: str | None = None,
        exclude_source_prefix: str | None = None,
        include_superseded: bool = False,
        alias: str = "m",
    ) -> tuple[str, list[Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if not include_superseded:
            clauses.append(f"{alias}.superseded_by IS NULL")
        if project:
            clauses.append(f"{alias}.project = ?")
            params.append(project)
        if kind:
            clauses.append(f"{alias}.kind = ?")
            params.append(kind)
        if source_prefix:
            clauses.append(f"{alias}.source LIKE ?")
            params.append(f"{source_prefix}%")
        if exclude_source_prefix:
            clauses.append(f"{alias}.source NOT LIKE ?")
            params.append(f"{exclude_source_prefix}%")
        return (" WHERE " + " AND ".join(clauses)) if clauses else "", params

    def recent(
        self,
        *,
        project: str | None = None,
        kind: str | None = None,
        source_prefix: str | None = None,
        exclude_source_prefix: str | None = None,
        include_superseded: bool = False,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        where, params = self._build_filters(
            project=project,
            kind=kind,
            source_prefix=source_prefix,
            exclude_source_prefix=exclude_source_prefix,
            include_superseded=include_superseded,
        )
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT m.* FROM memories m {where} ORDER BY m.updated_at DESC LIMIT ?",
                (*params, max(1, min(100, int(limit)))),
            ).fetchall()
            return [self._row_to_dict(r) for r in rows]

    def search(
        self,
        query: str,
        *,
        project: str | None = None,
        kind: str | None = None,
        source_prefix: str | None = None,
        exclude_source_prefix: str | None = None,
        include_superseded: bool = False,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        limit = max(1, min(50, int(limit)))
        where, params = self._build_filters(
            project=project,
            kind=kind,
            source_prefix=source_prefix,
            exclude_source_prefix=exclude_source_prefix,
            include_superseded=include_superseded,
        )
        tokens = [t for t in re.findall(r"[\w-]+", query, flags=re.UNICODE) if len(t) >= 2]
        fts_query = " OR ".join(f'"{t}"*' for t in tokens[:12]) if tokens else ""

        q_vec = None
        if self.tei_url and query.strip():
            vecs = _tei_embed(self.tei_url, [query], kind="query", timeout=self.tei_timeout)
            if vecs:
                q_vec = vecs[0]

        with self._connect() as conn:
            lex_ranks: dict[str, int] = {}
            records: dict[str, dict[str, Any]] = {}
            if fts_query:
                join_where = f"AND {where[7:]}" if where else ""
                try:
                    rows = conn.execute(
                        f"""
                        SELECT m.*, bm25(memories_fts, 4.0, 2.0, 3.0, 2.0, 1.0) AS rank_score
                        FROM memories_fts
                        JOIN memories m ON m.id = memories_fts.id
                        WHERE memories_fts MATCH ? {join_where}
                        ORDER BY rank_score ASC
                        LIMIT ?
                        """,
                        (fts_query, *params, max(limit * 4, 32)),
                    ).fetchall()
                    for idx, row in enumerate(rows, start=1):
                        rec = self._row_to_dict(row)
                        records[rec["id"]] = rec
                        lex_ranks[rec["id"]] = idx
                except sqlite3.OperationalError:
                    pass

            sem_ranks: dict[str, int] = {}
            sem_sims: dict[str, float] = {}
            if q_vec:
                rows = conn.execute(
                    f"""
                    SELECT m.*, e.vector
                    FROM memories m
                    JOIN embeddings e ON e.memory_id = m.id
                    {where}
                    ORDER BY m.updated_at DESC
                    LIMIT 500
                    """,
                    tuple(params),
                ).fetchall()
                scored: list[tuple[float, dict[str, Any]]] = []
                for row in rows:
                    sim = _cosine(q_vec, _unpack_vec(row["vector"]))
                    if sim > 0.15:
                        rec = self._row_to_dict(row)
                        records[rec["id"]] = rec
                        scored.append((sim, rec))
                scored.sort(key=lambda pair: pair[0], reverse=True)
                for idx, (sim, rec) in enumerate(scored[: max(limit * 4, 32)], start=1):
                    sem_ranks[rec["id"]] = idx
                    sem_sims[rec["id"]] = sim

        k = 60.0
        hits: list[dict[str, Any]] = []
        for mid, rec in records.items():
            score = 0.0
            lr = lex_ranks.get(mid)
            sr = sem_ranks.get(mid)
            if lr is not None:
                score += 1.0 / (k + lr)
            if sr is not None:
                score += 1.25 / (k + sr)
            score *= 1.0 + (rec["importance"] - 3) * 0.08
            hits.append(
                {
                    "memory": rec,
                    "score": round(score, 5),
                    "lexical_rank": lr,
                    "semantic_rank": sr,
                    "semantic_similarity": round(sem_sims[mid], 4) if mid in sem_sims else None,
                }
            )
        hits.sort(key=lambda h: (h["score"], h["memory"]["updated_at"]), reverse=True)
        return hits[:limit]

    def reindex_from_vault(self) -> dict[str, int]:
        with self._lock:
            records: list[dict[str, Any]] = []
            projects_dir = self.vault_dir / "projects"
            if projects_dir.exists():
                for md in sorted(projects_dir.rglob("*.md")):
                    rec = self._parse_markdown(md)
                    if rec is not None:
                        records.append(rec)

            embedded = 0
            with self._connect() as conn:
                conn.executescript("DELETE FROM embeddings; DELETE FROM memories_fts; DELETE FROM memories;")
                for i in range(0, len(records), 16):
                    batch = records[i : i + 16]
                    vecs = (
                        _tei_embed(
                            self.tei_url,
                            [f"{r['title']}\n{r['content']}" for r in batch],
                            kind="passage",
                            timeout=max(self.tei_timeout, 10.0),
                        )
                        if self.tei_url
                        else None
                    )
                    for idx, rec in enumerate(batch):
                        vec = vecs[idx] if (vecs and idx < len(vecs)) else None
                        if vec is not None:
                            embedded += 1
                        self._upsert_index(conn, rec, embedding=vec)
                conn.commit()
            return {"indexed": len(records), "embedded": embedded}

    def stats(self) -> dict[str, Any]:
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
            active = conn.execute("SELECT COUNT(*) FROM memories WHERE superseded_by IS NULL").fetchone()[0]
            embedded = conn.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0]
            by_source = [
                {"source": r[0], "count": r[1]}
                for r in conn.execute(
                    "SELECT source, COUNT(*) FROM memories WHERE superseded_by IS NULL GROUP BY source ORDER BY COUNT(*) DESC"
                ).fetchall()
            ]
            by_kind = [
                {"kind": r[0], "count": r[1]}
                for r in conn.execute(
                    "SELECT kind, COUNT(*) FROM memories WHERE superseded_by IS NULL GROUP BY kind ORDER BY COUNT(*) DESC"
                ).fetchall()
            ]
            projects = [
                {"project": r[0], "count": r[1], "last_updated": r[2]}
                for r in conn.execute(
                    "SELECT project, COUNT(*), MAX(updated_at) FROM memories WHERE superseded_by IS NULL GROUP BY project ORDER BY MAX(updated_at) DESC"
                ).fetchall()
            ]
        return {
            "total": total,
            "active": active,
            "superseded": total - active,
            "embedded": embedded,
            "by_source": by_source,
            "by_kind": by_kind,
            "projects": projects,
            "embeddings_enabled": bool(self.tei_url),
            "git_enabled": self.git_enabled,
            "vault_dir": str(self.vault_dir),
        }


_ENGINE_LOCK = threading.Lock()
_ENGINE: CortexEngine | None = None


def get_engine() -> CortexEngine:
    global _ENGINE
    with _ENGINE_LOCK:
        if _ENGINE is None:
            _ENGINE = CortexEngine()
        return _ENGINE
