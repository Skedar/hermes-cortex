from pathlib import Path

from hermes_cortex.config import CortexSettings
from hermes_cortex.models import HandoffCreate, MemoryCreate, SearchQuery
from hermes_cortex.service import CortexService


class FakeEmbedder:
    enabled = True

    def embed(self, texts, kind):
        vecs = []
        for t in texts:
            low = t.lower()
            v = [
                1.0 if ("webapp" in low or "port" in low) else 0.0,
                1.0 if ("render" in low or "shader" in low or "webgl" in low) else 0.0,
                1.0 if ("security" in low or "owasp" in low or "auth" in low) else 0.0,
                0.2,
            ]
            vecs.append(v)
        return vecs


def _make_service(tmp_path: Path, embedder=None) -> CortexService:
    settings = CortexSettings(
        data_dir=tmp_path,
        vault_dir=tmp_path / "vault",
        index_path=tmp_path / "index.sqlite",
        git_enabled=True,
        redact_secrets=True,
    )
    return CortexService(settings, embedder=embedder)


def test_save_dedup_supersede_and_reindex(tmp_path: Path):
    svc = _make_service(tmp_path, embedder=FakeEmbedder())
    try:
        r1, created1 = svc.save(
            MemoryCreate(
                title="Webapp Port Decision",
                content="Hermes runs on port 9119 with token sk-proj-abcdefghijklmnopqrstuvwxyz123456",
                kind="decision",
                project="example-server",
                source="hermes:default",
                tags=["server", "webapp"],
                importance=4,
            )
        )
        assert created1 is True
        assert r1.redacted_count == 1
        assert "sk-proj-" not in r1.content
        assert (tmp_path / "vault" / r1.vault_path).exists()

        # Exact duplicate returns existing without creating a second file
        r1_dup, created_dup = svc.save(
            MemoryCreate(
                title="Webapp Port Decision",
                content="Hermes runs on port 9119 with token sk-proj-abcdefghijklmnopqrstuvwxyz123456",
                kind="decision",
                project="example-server",
                source="hermes:default",
                tags=["server", "webapp"],
            )
        )
        assert created_dup is False
        assert r1_dup.id == r1.id

        # Supersede old decision with new port 9120
        r2, created2 = svc.save(
            MemoryCreate(
                title="Webapp Port Migrated to 9120",
                content="Hermes Webapp now runs natively on port 9120.",
                kind="decision",
                project="example-server",
                source="omarchy:antigravity",
                supersedes=r1.id,
                importance=5,
            )
        )
        assert created2 is True
        assert svc.get(r1.id).superseded_by == r2.id

        # Default search excludes superseded records and finds the new one
        hits = svc.search(SearchQuery(query="Webapp port 9120", project="example-server"))
        assert len(hits) == 1
        assert hits[0].memory.id == r2.id

        # Reindex rebuilds SQLite completely from Markdown files on disk
        res = svc.reindex_from_vault()
        assert res["indexed"] == 2
        assert res["embedded"] == 2
        assert svc.get(r1.id).superseded_by == r2.id
        assert svc.get(r2.id).project == "example-server"
    finally:
        svc.close()


def test_bidirectional_handoff_and_source_filters(tmp_path: Path):
    svc = _make_service(tmp_path, embedder=FakeEmbedder())
    try:
        h1, _ = svc.create_handoff(
            HandoffCreate(
                project="demo-app",
                from_agent="omarchy:antigravity",
                to_agent="hermes:default",
                summary="Implemented WebGL shader pipeline and fixed delta-time jitter.",
                completed=["Built post-processing bloom pass"],
                next_steps=["Run visual regression check"],
                files_touched=["src/render/bloom.ts"],
            )
        )
        assert h1.kind == "handoff"
        assert h1.source == "omarchy:antigravity"

        # Hermes fetches memories EXCLUDING its own source prefix
        for_hermes = svc.search(
            SearchQuery(query="shader WebGL", exclude_source_prefix="hermes:")
        )
        assert len(for_hermes) == 1
        assert for_hermes[0].memory.id == h1.id

        # External agent fetches memories ONLY from Hermes
        m_hermes, _ = svc.save(
            MemoryCreate(
                title="OWASP auth audit",
                content="Security check found missing CSRF token on webhook endpoint.",
                kind="fact",
                project="demo-app",
                source="hermes:default",
            )
        )
        from_hermes = svc.search(
            SearchQuery(query="OWASP security auth", source_prefix="hermes:")
        )
        assert len(from_hermes) == 1
        assert from_hermes[0].memory.id == m_hermes.id
    finally:
        svc.close()
