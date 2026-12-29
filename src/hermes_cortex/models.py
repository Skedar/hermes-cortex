"""Core domain models for hermes-universal-cortex."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import re
from typing import Any, Literal
import uuid

from pydantic import BaseModel, Field, field_validator

MemoryKind = Literal["fact", "decision", "handoff", "episode", "preference", "procedure"]

_SLUG_RE = re.compile(r"[^a-z0-9._-]+")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def normalize_project(project: str | None) -> str:
    if not project:
        return "global"
    cleaned = _SLUG_RE.sub("-", project.strip().lower()).strip("-._")
    return cleaned[:64] if cleaned else "global"


def normalize_tags(tags: list[str] | None) -> list[str]:
    if not tags:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for tag in tags:
        cleaned = _SLUG_RE.sub("-", str(tag).strip().lower()).strip("-._")
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned[:48])
    return out[:24]


def compute_content_hash(kind: str, project: str, title: str, content: str) -> str:
    canonical = f"{kind.strip().lower()}\n{normalize_project(project)}\n{title.strip()}\n{content.strip()}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def generate_memory_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    return f"mem_{stamp}_{uuid.uuid4().hex[:8]}"


class MemoryCreate(BaseModel):
    """Input payload for storing a new memory or handoff."""

    title: str = Field(..., min_length=1, max_length=240)
    content: str = Field(..., min_length=1, max_length=32_000)
    kind: MemoryKind = "fact"
    project: str = "global"
    source: str = Field(default="external:unknown", min_length=1, max_length=120)
    origin_id: str | None = Field(default=None, max_length=160)
    tags: list[str] = Field(default_factory=list)
    importance: int = Field(default=3, ge=1, le=5)
    supersedes: str | None = Field(default=None, max_length=80)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("project", mode="before")
    @classmethod
    def _v_project(cls, v: Any) -> str:
        return normalize_project(str(v) if v is not None else "global")

    @field_validator("tags", mode="before")
    @classmethod
    def _v_tags(cls, v: Any) -> list[str]:
        if isinstance(v, str):
            return normalize_tags([x for x in v.split(",") if x.strip()])
        return normalize_tags(v if isinstance(v, list) else [])


class HandoffCreate(BaseModel):
    """Structured cross-agent handoff payload (Hermes <-> external AI harnesses)."""

    project: str = "global"
    from_agent: str = Field(..., min_length=1, max_length=120)
    to_agent: str = Field(default="any", min_length=1, max_length=120)
    summary: str = Field(..., min_length=1, max_length=16_000)
    completed: list[str] = Field(default_factory=list)
    next_steps: list[str] = Field(default_factory=list)
    blockers: list[str] = Field(default_factory=list)
    files_touched: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)

    @field_validator("project", mode="before")
    @classmethod
    def _v_project(cls, v: Any) -> str:
        return normalize_project(str(v) if v is not None else "global")


class MemoryRecord(BaseModel):
    """Canonical stored memory record (persisted as Markdown + indexed in SQLite)."""

    id: str
    title: str
    content: str
    kind: MemoryKind
    project: str
    source: str
    origin_id: str | None = None
    tags: list[str] = Field(default_factory=list)
    importance: int = 3
    supersedes: str | None = None
    superseded_by: str | None = None
    content_hash: str
    created_at: str
    updated_at: str
    vault_path: str = ""
    redacted_count: int = 0
    metadata: dict[str, Any] = Field(default_factory=dict)


class SearchQuery(BaseModel):
    query: str = Field(..., min_length=1, max_length=1000)
    project: str | None = None
    kind: MemoryKind | None = None
    source_prefix: str | None = None
    exclude_source_prefix: str | None = None
    include_superseded: bool = False
    limit: int = Field(default=8, ge=1, le=50)


class SearchHit(BaseModel):
    memory: MemoryRecord
    score: float
    lexical_rank: int | None = None
    semantic_rank: int | None = None
    semantic_similarity: float | None = None
