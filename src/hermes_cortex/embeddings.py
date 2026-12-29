"""Optional local TEI embeddings client (zero LLM API cost, graceful offline degradation)."""
from __future__ import annotations

import logging
import math
from typing import Literal, Protocol

import httpx

logger = logging.getLogger(__name__)


class EmbeddingProvider(Protocol):
    """Pluggable embedding interface (TEI, custom local model, or disabled)."""

    @property
    def enabled(self) -> bool: ...

    def embed(self, texts: list[str], kind: Literal["query", "passage"]) -> list[list[float]] | None: ...


class NullEmbeddingProvider:
    @property
    def enabled(self) -> bool:
        return False

    def embed(self, texts: list[str], kind: Literal["query", "passage"]) -> list[list[float]] | None:
        return None


class TEIEmbeddingProvider:
    """Client for HuggingFace Text Embeddings Inference (local TEI endpoint)."""

    def __init__(self, base_url: str, timeout: float = 5.0) -> None:
        self._base_url = base_url.strip().rstrip("/")
        self._timeout = timeout
        self._model_id: str | None = None

    @property
    def enabled(self) -> bool:
        return bool(self._base_url)

    def _uses_e5_prefix(self) -> bool:
        if self._model_id is None:
            try:
                with httpx.Client(timeout=httpx.Timeout(self._timeout, connect=2.0), trust_env=False) as client:
                    r = client.get(f"{self._base_url}/info")
                    if r.status_code == 200:
                        self._model_id = str(r.json().get("model_id", ""))
            except Exception:
                self._model_id = ""
        return "e5" in (self._model_id or "").lower()

    def embed(self, texts: list[str], kind: Literal["query", "passage"]) -> list[list[float]] | None:
        if not self.enabled or not texts:
            return None
        prefix = f"{kind}: " if self._uses_e5_prefix() else ""
        inputs = [f"{prefix}{t[:6000]}" for t in texts]
        try:
            with httpx.Client(timeout=httpx.Timeout(self._timeout, connect=2.0), trust_env=False) as client:
                r = client.post(
                    f"{self._base_url}/embed",
                    json={"inputs": inputs, "normalize": True, "truncate": True},
                )
                r.raise_for_status()
                vectors = r.json()
            if not isinstance(vectors, list) or len(vectors) != len(texts):
                return None
            for vec in vectors:
                if not isinstance(vec, list) or not vec or any(not math.isfinite(float(x)) for x in vec):
                    return None
            return [[float(x) for x in vec] for vec in vectors]
        except Exception as exc:
            logger.debug("TEI embedding unavailable (%s); falling back to lexical FTS5", exc)
            return None


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)
