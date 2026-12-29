"""Hermes Webapp backend routes for Hermes Cortex — mounted at /api/plugins/hermes-cortex/."""
from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

_CORE_PATH = Path(__file__).resolve().parents[1] / "core.py"
_spec = importlib.util.spec_from_file_location("hermes_cortex_plugin_core", _CORE_PATH)
assert _spec and _spec.loader
_core = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_core)

router = APIRouter()


class MemoryIn(BaseModel):
    title: str = Field(..., min_length=1, max_length=240)
    content: str = Field(..., min_length=1)
    kind: str = Field(default="fact")
    project: str = Field(default="global")
    source: str = Field(default="webapp:user")
    origin_id: str | None = None
    tags: list[str] = Field(default_factory=list)
    importance: int = Field(default=3, ge=1, le=5)
    supersedes: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class HandoffIn(BaseModel):
    project: str = Field(..., min_length=1, max_length=80)
    from_agent: str = Field(default="webapp:user")
    to_agent: str = Field(default="hermes:default")
    summary: str = Field(..., min_length=1)
    completed: list[str] = Field(default_factory=list)
    next_steps: list[str] = Field(default_factory=list)
    blockers: list[str] = Field(default_factory=list)
    files_touched: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)


class SearchIn(BaseModel):
    query: str = Field(..., min_length=1)
    project: str | None = None
    kind: str | None = None
    source_prefix: str | None = None
    exclude_source_prefix: str | None = None
    include_superseded: bool = False
    limit: int = Field(default=8, ge=1, le=50)


@router.get("/health")
def health() -> dict[str, Any]:
    eng = _core.get_engine()
    return {
        "status": "ok",
        "service": "hermes-cortex",
        "mode": "hermes-webapp-plugin",
        "version": "0.2.0",
        "embeddings_enabled": bool(eng.tei_url),
        "git_enabled": eng.git_enabled,
        "vault_dir": str(eng.vault_dir),
    }


@router.get("/stats")
def stats() -> dict[str, Any]:
    return _core.get_engine().stats()


@router.get("/memories")
def list_memories(
    project: str | None = None,
    kind: str | None = None,
    source_prefix: str | None = None,
    exclude_source_prefix: str | None = None,
    include_superseded: bool = False,
    limit: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    items = _core.get_engine().recent(
        project=project,
        kind=kind,
        source_prefix=source_prefix,
        exclude_source_prefix=exclude_source_prefix,
        include_superseded=include_superseded,
        limit=limit,
    )
    return {"count": len(items), "items": items}


@router.get("/memories/{memory_id}")
def get_memory(memory_id: str) -> dict[str, Any]:
    rec = _core.get_engine().get(memory_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="Memory not found")
    return rec


@router.post("/memories")
def create_memory(payload: MemoryIn) -> dict[str, Any]:
    rec, created = _core.get_engine().save(
        title=payload.title,
        content=payload.content,
        kind=payload.kind,
        project=payload.project,
        source=payload.source,
        origin_id=payload.origin_id,
        tags=payload.tags,
        importance=payload.importance,
        supersedes=payload.supersedes,
        metadata=payload.metadata,
    )
    return {"created": created, "memory": rec}


@router.post("/handoffs")
def create_handoff(payload: HandoffIn) -> dict[str, Any]:
    rec, created = _core.get_engine().create_handoff(
        project=payload.project,
        summary=payload.summary,
        from_agent=payload.from_agent,
        to_agent=payload.to_agent,
        completed=payload.completed,
        next_steps=payload.next_steps,
        blockers=payload.blockers,
        files_touched=payload.files_touched,
        tags=payload.tags,
    )
    return {"created": created, "handoff": rec}


@router.post("/search")
def search_memories(payload: SearchIn) -> dict[str, Any]:
    hits = _core.get_engine().search(
        payload.query,
        project=payload.project,
        kind=payload.kind,
        source_prefix=payload.source_prefix,
        exclude_source_prefix=payload.exclude_source_prefix,
        include_superseded=payload.include_superseded,
        limit=payload.limit,
    )
    return {"count": len(hits), "hits": hits}


@router.post("/reindex")
def reindex() -> dict[str, Any]:
    return _core.get_engine().reindex_from_vault()
