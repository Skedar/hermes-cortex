"""Git-backed Markdown vault — human-readable, transparent source of truth."""
from __future__ import annotations

import logging
import os
from pathlib import Path
import re
import subprocess
from typing import Any

import yaml

from hermes_cortex.models import MemoryRecord, normalize_project

logger = logging.getLogger(__name__)

_FM_RE = re.compile(r"\A---\n(.*?)\n---\n?(.*)\Z", re.DOTALL)


def _slugify(text: str, max_len: int = 48) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.strip().lower()).strip("-")
    return (slug[:max_len].strip("-")) or "note"


class MarkdownVault:
    """Stores every memory as a Markdown file with YAML frontmatter under `vault_dir`."""

    def __init__(self, vault_dir: Path, *, git_enabled: bool = True) -> None:
        self.vault_dir = vault_dir.resolve()
        self.git_enabled = git_enabled
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        if self.git_enabled:
            self._ensure_git_repo()

    def _run_git(self, *args: str) -> bool:
        try:
            res = subprocess.run(
                ["git", "-C", str(self.vault_dir), *args],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            return res.returncode == 0
        except OSError:
            return False

    def _ensure_git_repo(self) -> None:
        if (self.vault_dir / ".git").exists():
            return
        if self._run_git("init", "-q"):
            self._run_git("config", "user.name", "Hermes Cortex")
            self._run_git("config", "user.email", "cortex@localhost")

    def _relative_path_for(self, record: MemoryRecord) -> Path:
        if record.vault_path:
            return Path(record.vault_path)
        proj = normalize_project(record.project)
        slug = _slugify(record.title)
        filename = f"{record.id}_{slug}.md"
        if record.kind == "handoff":
            return Path("handoffs") / proj / filename
        if proj == "global":
            return Path("global") / record.kind / filename
        return Path("projects") / proj / record.kind / filename

    @staticmethod
    def serialize(record: MemoryRecord) -> str:
        fm: dict[str, Any] = {
            "id": record.id,
            "title": record.title,
            "kind": record.kind,
            "project": record.project,
            "source": record.source,
            "origin_id": record.origin_id,
            "tags": record.tags,
            "importance": record.importance,
            "supersedes": record.supersedes,
            "superseded_by": record.superseded_by,
            "content_hash": record.content_hash,
            "created_at": record.created_at,
            "updated_at": record.updated_at,
            "redacted_count": record.redacted_count,
            "metadata": record.metadata,
        }
        # Drop None/empty optional keys for clean Markdown frontmatter
        clean_fm = {k: v for k, v in fm.items() if v is not None and v != {} and v != 0 or k in ("id", "title", "kind", "project", "source", "importance", "content_hash", "created_at", "updated_at")}
        front = yaml.safe_dump(clean_fm, sort_keys=False, allow_unicode=True).strip()
        body = f"# {record.title}\n\n{record.content.strip()}\n"
        return f"---\n{front}\n---\n\n{body}"

    @staticmethod
    def parse(raw: str, relative_path: str) -> MemoryRecord | None:
        m = _FM_RE.match(raw)
        if not m:
            return None
        meta = yaml.safe_load(m.group(1))
        if not isinstance(meta, dict) or not meta.get("id"):
            return None
        body = m.group(2).strip()
        title = str(meta.get("title") or "Untitled")
        heading_prefix = f"# {title}"
        if body.startswith(heading_prefix):
            body = body[len(heading_prefix):].lstrip("\r\n")
        return MemoryRecord(
            id=str(meta["id"]),
            title=title,
            content=body,
            kind=meta.get("kind", "fact"),
            project=normalize_project(meta.get("project", "global")),
            source=str(meta.get("source", "external:unknown")),
            origin_id=meta.get("origin_id"),
            tags=list(meta.get("tags") or []),
            importance=int(meta.get("importance", 3)),
            supersedes=meta.get("supersedes"),
            superseded_by=meta.get("superseded_by"),
            content_hash=str(meta.get("content_hash", "")),
            created_at=str(meta.get("created_at", "")),
            updated_at=str(meta.get("updated_at", meta.get("created_at", ""))),
            vault_path=relative_path,
            redacted_count=int(meta.get("redacted_count", 0)),
            metadata=dict(meta.get("metadata") or {}),
        )

    def write(self, record: MemoryRecord, *, commit_message: str | None = None) -> MemoryRecord:
        rel = self._relative_path_for(record)
        full = (self.vault_dir / rel).resolve()
        if not full.is_relative_to(self.vault_dir):
            raise ValueError("Refusing to write outside vault_dir")
        full.parent.mkdir(parents=True, exist_ok=True)
        updated = record.model_copy(update={"vault_path": rel.as_posix()})
        tmp = full.with_suffix(".md.tmp")
        tmp.write_text(self.serialize(updated), encoding="utf-8")
        os.replace(tmp, full)
        if self.git_enabled:
            self._run_git("add", rel.as_posix())
            msg = commit_message or f"cortex({updated.kind}): {updated.project} — {updated.title[:60]}"
            self._run_git("commit", "-q", "-m", msg)
        return updated

    def iter_records(self) -> list[MemoryRecord]:
        records: list[MemoryRecord] = []
        for path in sorted(self.vault_dir.rglob("*.md")):
            if ".git" in path.parts:
                continue
            rel = path.relative_to(self.vault_dir).as_posix()
            try:
                rec = self.parse(path.read_text(encoding="utf-8"), rel)
                if rec is not None:
                    records.append(rec)
            except Exception as exc:
                logger.warning("Skipping unreadable vault file %s: %s", rel, exc)
        return records
