"""Runtime configuration for hermes-cortex (Hub server & CLI client)."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path


def _bool_env(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass(slots=True)
class CortexSettings:
    """Configuration loaded from environment variables with clean defaults."""

    data_dir: Path
    vault_dir: Path
    index_path: Path
    host: str = "0.0.0.0"
    port: int = 30474
    auth_token: str = ""
    tei_url: str = ""
    tei_timeout: float = 5.0
    git_enabled: bool = True
    redact_secrets: bool = True
    max_content_chars: int = 32_000
    hub_url: str = "http://127.0.0.1:9120"

    @classmethod
    def from_env(cls, data_dir: Path | None = None) -> "CortexSettings":
        base = Path(
            data_dir
            or os.environ.get("CORTEX_DATA_DIR")
            or Path.home() / ".local" / "share" / "hermes-cortex"
        ).expanduser().resolve()
        vault = Path(os.environ.get("CORTEX_VAULT_DIR") or (base / "vault")).expanduser().resolve()
        index = Path(os.environ.get("CORTEX_INDEX_PATH") or (base / "index.sqlite")).expanduser().resolve()
        return cls(
            data_dir=base,
            vault_dir=vault,
            index_path=index,
            host=os.environ.get("CORTEX_HOST", "0.0.0.0"),
            port=int(os.environ.get("CORTEX_PORT", "30474")),
            auth_token=os.environ.get("CORTEX_AUTH_TOKEN", "").strip(),
            tei_url=os.environ.get("CORTEX_TEI_URL", "").strip().rstrip("/"),
            tei_timeout=float(os.environ.get("CORTEX_TEI_TIMEOUT", "5.0")),
            git_enabled=_bool_env("CORTEX_GIT_ENABLED", True),
            redact_secrets=_bool_env("CORTEX_REDACT_SECRETS", True),
            max_content_chars=int(os.environ.get("CORTEX_MAX_CONTENT_CHARS", "32000")),
            hub_url=os.environ.get("CORTEX_HUB_URL", "http://127.0.0.1:9120").strip().rstrip("/"),
        )
