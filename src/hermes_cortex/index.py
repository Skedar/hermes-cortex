"""Derived SQLite index with FTS5 lexical search + optional local vector hybrid RRF ranking."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import sqlite3
import threading
from typing import Any

from hermes_cortex.embeddings import cosine_similarity
from hermes_cortex.models import MemoryRecord, SearchHit, SearchQuery, normalize_project

_SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;

CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    kind TEXT NOT NULL,
    project TEXT NOT NULL,
    source TEXT NOT NULL,
    origin_id TEXT,
    tags_json TEXT NOT NULL,
    importance INTEGER NOT NULL DEFAULT 3,
    supersedes TEXT,
    superseded_by TEXT,
    content_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    vault_path TEXT NOT NULL,
    redacted_count INTEGER NOT NULL DEFAULT 0,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    embedding_json TEXT
);

CREATE INDEX IF NOT EXISTS idx_memories_hash ON memories(content_hash);
CREATE INDEX IF NOT EXISTS idx_memories_project ON memories(project);
CREATE INDEX IF NOT EXISTS idx_memories_kind ON memories(kind);
CREATE INDEX IF NOT EXISTS idx_memories_source ON memories(source);
CREATE INDEX IF NOT EXISTS idx_memories_created ON memories(created_at DESC);

CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    id UNINDEXED,
    title,
    content,
    tags,
    project,
    tokenize = 'unicode61 remove_diacritics 2'
);
"""

_TOKEN_RE = re.compile(r"[0-9A-Za-zÀ-ÖØ-öø-ÿ_]+")


def _build_fts_query(raw: str) -> str:
    tokens = [t for t in _TOKEN_RE.findall(raw) if len(t) >= 2]
    if not tokens:
        return ""
    # Prefix-OR query so multilingual natural-language questions match cleanly
    return " OR ".join(f'"{t}"*' for t in tokens[:16])


def _recency_boost(iso_ts: str) -> float:
    try:
        dt = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
        age_days = max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 86400.0)
        return 1.0 / (1.0 + math.log1p(age_days / 14.0))
    except Exception:
        return 0.8


class CortexIndex:
    """Thread-safe SQLite FTS5 + vector hybrid search index, always rebuildable from the Markdown vault."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path.resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> MemoryRecord:
        return MemoryRecord(
            id=row["id"],
            title=row["title"],
            content=row["content"],
            kind=row["kind"],
            project=row["project"],
            source=row["source"],
            origin_id=row["origin_id"],
            tags=json.loads(row["tags_json"]),
            importance=row["importance"],
            supersedes=row["supersedes"],
            superseded_by=row["superseded_by"],
            content_hash=row["content_hash"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            vault_path=row["vault_path"],
            redacted_count=row["redacted_count"],
            metadata=json.loads(row["metadata_json"]),
        )

    def upsert(self, record: MemoryRecord, embedding: list[float] | None = None) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """
                INSERT INTO memories (
                    id, title, content, kind, project, source, origin_id, tags_json,
                    importance, supersedes, superseded_by, content_hash, created_at,
                    updated_at, vault_path, redacted_count, metadata_json, embedding_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    title=excluded.title,
                    content=excluded.content,
                    kind=excluded.kind,
                    project=excluded.project,
                    source=excluded.source,
                    origin_id=excluded.origin_id,
                    tags_json=excluded.tags_json,
                    importance=excluded.importance,
                    supersedes=excluded.supersedes,
                    superseded_by=excluded.superseded_by,
                    content_hash=excluded.content_hash,
                    updated_at=excluded.updated_at,
                    vault_path=excluded.vault_path,
                    redacted_count=excluded.redacted_count,
                    metadata_json=excluded.metadata_json,
                    embedding_json=COALESCE(excluded.embedding_json, memories.embedding_json)
                """,
                (
                    record.id,
                    record.title,
                    record.content,
                    record.kind,
                    record.project,
                    record.source,
                    record.origin_id,
                    json.dumps(record.tags, ensure_ascii=False),
                    record.importance,
                    record.supersedes,
                    record.superseded_by,
                    record.content_hash,
                    record.created_at,
                    record.updated_at,
                    record.vault_path,
                    record.redacted_count,
                    json.dumps(record.metadata, ensure_ascii=False),
                    json.dumps(embedding) if embedding is not None else None,
                ),
            )
            cur.execute("DELETE FROM memories_fts WHERE id = ?", (record.id,))
            cur.execute(
                "INSERT INTO memories_fts (id, title, content, tags, project) VALUES (?, ?, ?, ?, ?)",
                (record.id, record.title, record.content, " ".join(record.tags), record.project),
            )
            self._conn.commit()

    def clear(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM memories")
            self._conn.execute("DELETE FROM memories_fts")
            self._conn.commit()

    def get(self, memory_id: str) -> MemoryRecord | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
            return self._row_to_record(row) if row else None

    def find_by_hash(self, content_hash: str) -> MemoryRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM memories WHERE content_hash = ? AND superseded_by IS NULL ORDER BY created_at DESC LIMIT 1",
                (content_hash,),
            ).fetchone()
            return self._row_to_record(row) if row else None

    def _build_filters(self, q: SearchQuery) -> tuple[str, list[Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if not q.include_superseded:
            clauses.append("m.superseded_by IS NULL")
        if q.project:
            clauses.append("m.project = ?")
            params.append(normalize_project(q.project))
        if q.kind:
            clauses.append("m.kind = ?")
            params.append(q.kind)
        if q.source_prefix:
            clauses.append("m.source LIKE ?")
            params.append(f"{q.source_prefix}%")
        if q.exclude_source_prefix:
            clauses.append("m.source NOT LIKE ?")
            params.append(f"{q.exclude_source_prefix}%")
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        return where, params

    def search(self, q: SearchQuery, query_embedding: list[float] | None = None) -> list[SearchHit]:
        where, params = self._build_filters(q)
        lexical_ranks: dict[str, int] = {}
        records: dict[str, MemoryRecord] = {}

        with self._lock:
            fts_q = _build_fts_query(q.query)
            if fts_q:
                sql = f"""
                    SELECT m.*, bm25(memories_fts) AS bm25_score
                    FROM memories_fts f
                    JOIN memories m ON m.id = f.id
                    {where} {'AND' if where else 'WHERE'} memories_fts MATCH ?
                    ORDER BY bm25_score ASC
                    LIMIT ?
                """
                rows = self._conn.execute(sql, [*params, fts_q, max(30, q.limit * 5)]).fetchall()
                for rank, row in enumerate(rows, start=1):
                    rec = self._row_to_record(row)
                    records[rec.id] = rec
                    lexical_ranks[rec.id] = rank

            semantic_ranks: dict[str, int] = {}
            semantic_sims: dict[str, float] = {}
            if query_embedding is not None:
                sql_vec = f"SELECT * FROM memories m {where} {'AND' if where else 'WHERE'} m.embedding_json IS NOT NULL"
                scored: list[tuple[float, MemoryRecord]] = []
                for row in self._conn.execute(sql_vec, params).fetchall():
                    vec = json.loads(row["embedding_json"])
                    sim = cosine_similarity(query_embedding, vec)
                    if sim > 0.15:
                        rec = self._row_to_record(row)
                        scored.append((sim, rec))
                scored.sort(key=lambda item: item[0], reverse=True)
                for rank, (sim, rec) in enumerate(scored[: max(30, q.limit * 5)], start=1):
                    records[rec.id] = rec
                    semantic_ranks[rec.id] = rank
                    semantic_sims[rec.id] = round(sim, 4)

        # Reciprocal Rank Fusion (RRF) + importance + mild recency boost
        k_rrf = 40.0
        hits: list[SearchHit] = []
        for mid, rec in records.items():
            rrf = 0.0
            if mid in lexical_ranks:
                rrf += 1.0 / (k_rrf + lexical_ranks[mid])
            if mid in semantic_ranks:
                rrf += 1.25 / (k_rrf + semantic_ranks[mid])
            imp_mult = 0.85 + (0.075 * rec.importance)  # 0.925 .. 1.225
            recency_mult = 0.85 + (0.15 * _recency_boost(rec.updated_at))
            kind_mult = 1.12 if rec.kind in ("decision", "handoff", "preference") else 1.0
            final_score = round(rrf * imp_mult * recency_mult * kind_mult, 6)
            hits.append(
                SearchHit(
                    memory=rec,
                    score=final_score,
                    lexical_rank=lexical_ranks.get(mid),
                    semantic_rank=semantic_ranks.get(mid),
                    semantic_similarity=semantic_sims.get(mid),
                )
            )
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[: q.limit]

    def recent(
        self,
        *,
        project: str | None = None,
        kind: str | None = None,
        source_prefix: str | None = None,
        exclude_source_prefix: str | None = None,
        since: str | None = None,
        include_superseded: bool = False,
        limit: int = 20,
    ) -> list[MemoryRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if not include_superseded:
            clauses.append("superseded_by IS NULL")
        if project:
            clauses.append("project = ?")
            params.append(normalize_project(project))
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        if source_prefix:
            clauses.append("source LIKE ?")
            params.append(f"{source_prefix}%")
        if exclude_source_prefix:
            clauses.append("source NOT LIKE ?")
            params.append(f"{exclude_source_prefix}%")
        if since:
            clauses.append("updated_at > ?")
            params.append(since)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM memories {where} ORDER BY updated_at DESC LIMIT ?",
                [*params, limit],
            ).fetchall()
            return [self._row_to_record(r) for r in rows]

    def list_projects(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT project, COUNT(*) AS count, MAX(updated_at) AS last_updated
                FROM memories
                WHERE superseded_by IS NULL
                GROUP BY project
                ORDER BY last_updated DESC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def stats(self) -> dict[str, Any]:
        with self._lock:
            total = self._conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
            active = self._conn.execute("SELECT COUNT(*) FROM memories WHERE superseded_by IS NULL").fetchone()[0]
            embedded = self._conn.execute("SELECT COUNT(*) FROM memories WHERE embedding_json IS NOT NULL").fetchone()[0]
            by_source = [
                dict(r)
                for r in self._conn.execute(
                    "SELECT source, COUNT(*) AS count FROM memories WHERE superseded_by IS NULL GROUP BY source ORDER BY count DESC"
                ).fetchall()
            ]
            by_kind = [
                dict(r)
                for r in self._conn.execute(
                    "SELECT kind, COUNT(*) AS count FROM memories WHERE superseded_by IS NULL GROUP BY kind ORDER BY count DESC"
                ).fetchall()
            ]
            return {
                "total": total,
                "active": active,
                "superseded": total - active,
                "embedded": embedded,
                "by_source": by_source,
                "by_kind": by_kind,
                "projects": self.list_projects(),
            }
