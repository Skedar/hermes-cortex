"""High-level CortexService orchestrating Vault (Markdown+Git), Index (FTS5+TEI), Redactor, and Deduplication."""
from __future__ import annotations

from typing import Any

from hermes_cortex.config import CortexSettings
from hermes_cortex.embeddings import EmbeddingProvider, NullEmbeddingProvider, TEIEmbeddingProvider
from hermes_cortex.index import CortexIndex
from hermes_cortex.models import (
    HandoffCreate,
    MemoryCreate,
    MemoryRecord,
    SearchHit,
    SearchQuery,
    compute_content_hash,
    generate_memory_id,
    utc_now_iso,
)
from hermes_cortex.redactor import redact_text
from hermes_cortex.vault import MarkdownVault


class CortexService:
    """Core service shared by REST API, MCP server, Web UI, and CLI."""

    def __init__(
        self,
        settings: CortexSettings,
        *,
        embedder: EmbeddingProvider | None = None,
    ) -> None:
        self.settings = settings
        self.vault = MarkdownVault(settings.vault_dir, git_enabled=settings.git_enabled)
        self.index = CortexIndex(settings.index_path)
        if embedder is not None:
            self.embedder: EmbeddingProvider = embedder
        elif settings.tei_url:
            self.embedder = TEIEmbeddingProvider(settings.tei_url, timeout=settings.tei_timeout)
        else:
            self.embedder = NullEmbeddingProvider()

    def close(self) -> None:
        self.index.close()

    def save(self, payload: MemoryCreate) -> tuple[MemoryRecord, bool]:
        """Store a memory idempotently. Returns `(record, created)` where `created=False` on exact dedup."""
        title = payload.title.strip()
        content = payload.content.strip()[: self.settings.max_content_chars]
        redacted_count = 0
        if self.settings.redact_secrets:
            title, r1 = redact_text(title)
            content, r2 = redact_text(content)
            redacted_count = r1 + r2

        content_hash = compute_content_hash(payload.kind, payload.project, title, content)
        existing = self.index.find_by_hash(content_hash)
        if existing is not None:
            return existing, False

        now = utc_now_iso()
        record = MemoryRecord(
            id=generate_memory_id(),
            title=title,
            content=content,
            kind=payload.kind,
            project=payload.project,
            source=payload.source.strip(),
            origin_id=payload.origin_id,
            tags=payload.tags,
            importance=payload.importance,
            supersedes=payload.supersedes,
            content_hash=content_hash,
            created_at=now,
            updated_at=now,
            redacted_count=redacted_count,
            metadata=payload.metadata,
        )

        # If superseding an older memory, link both ways in Vault and Index
        if payload.supersedes:
            old = self.index.get(payload.supersedes)
            if old is not None and old.superseded_by is None:
                old_updated = old.model_copy(update={"superseded_by": record.id, "updated_at": now})
                old_written = self.vault.write(
                    old_updated,
                    commit_message=f"cortex(supersede): {old.id} -> {record.id}",
                )
                self.index.upsert(old_written)

        written = self.vault.write(record)
        vec = None
        if self.embedder.enabled:
            vecs = self.embedder.embed([f"{written.title}\n{written.content}"], kind="passage")
            if vecs:
                vec = vecs[0]
        self.index.upsert(written, embedding=vec)
        return written, True

    def create_handoff(self, payload: HandoffCreate) -> tuple[MemoryRecord, bool]:
        """Format and store a structured cross-agent handoff."""
        sections = [
            f"**From:** `{payload.from_agent}`  \n**To:** `{payload.to_agent}`",
            f"\n## Summary\n{payload.summary.strip()}",
        ]
        if payload.completed:
            sections.append("\n## Completed\n" + "\n".join(f"- {item}" for item in payload.completed))
        if payload.next_steps:
            sections.append("\n## Next Steps\n" + "\n".join(f"- {item}" for item in payload.next_steps))
        if payload.blockers:
            sections.append("\n## Blockers / Risks\n" + "\n".join(f"- {item}" for item in payload.blockers))
        if payload.files_touched:
            sections.append("\n## Files Touched\n" + "\n".join(f"- `{item}`" for item in payload.files_touched))

        tags = list(dict.fromkeys([*payload.tags, "handoff"]))
        mem = MemoryCreate(
            title=f"Handoff [{payload.project}]: {payload.from_agent} -> {payload.to_agent}",
            content="\n".join(sections),
            kind="handoff",
            project=payload.project,
            source=payload.from_agent,
            tags=tags,
            importance=4,
            metadata={
                "from_agent": payload.from_agent,
                "to_agent": payload.to_agent,
                "files_touched": payload.files_touched,
            },
        )
        return self.save(mem)

    def search(self, query: SearchQuery) -> list[SearchHit]:
        q_vec = None
        if self.embedder.enabled:
            vecs = self.embedder.embed([query.query], kind="query")
            if vecs:
                q_vec = vecs[0]
        return self.index.search(query, query_embedding=q_vec)

    def get(self, memory_id: str) -> MemoryRecord | None:
        return self.index.get(memory_id)

    def recent(self, **kwargs: Any) -> list[MemoryRecord]:
        return self.index.recent(**kwargs)

    def reindex_from_vault(self) -> dict[str, int]:
        """Rebuild the SQLite FTS5 + embedding index completely from Markdown files on disk."""
        records = self.vault.iter_records()
        self.index.clear()
        embedded = 0
        for i in range(0, len(records), 16):
            batch = records[i : i + 16]
            vecs = (
                self.embedder.embed([f"{r.title}\n{r.content}" for r in batch], kind="passage")
                if self.embedder.enabled
                else None
            )
            for idx, rec in enumerate(batch):
                vec = vecs[idx] if (vecs and idx < len(vecs)) else None
                if vec is not None:
                    embedded += 1
                self.index.upsert(rec, embedding=vec)
        return {"indexed": len(records), "embedded": embedded}

    def stats(self) -> dict[str, Any]:
        st = self.index.stats()
        st["embeddings_enabled"] = self.embedder.enabled
        st["git_enabled"] = self.vault.git_enabled
        return st
