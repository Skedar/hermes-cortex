"""Secret redaction guard to ensure tokens, keys, and passwords are never persisted to shared memory."""
from __future__ import annotations

import re

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----")),
    ("openai_key", re.compile(r"\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_-]{20,}\b")),
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}\b")),
    ("google_key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{24,}\b|\bgithub_pat_[A-Za-z0-9_]{30,}\b")),
    ("nvidia_key", re.compile(r"\bnvapi-[A-Za-z0-9_-]{20,}\b")),
    ("telegram_token", re.compile(r"\b\d{8,12}:[A-Za-z0-9_-]{30,}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    ("bearer_header", re.compile(r"(?i)\b(Authorization\s*:\s*Bearer\s+)([A-Za-z0-9._~+/=-]{16,})")),
    (
        "kv_secret",
        re.compile(
            r"(?i)\b([A-Z0-9_]*(?:API_KEY|SECRET|PASSWORD|PASSWD|ACCESS_TOKEN|BOT_TOKEN|AUTH_TOKEN|PRIVATE_KEY)\s*[:=]\s*['\"]?)([^\s'\",;}{]{12,})(['\"]?)"
        ),
    ),
)


def redact_text(text: str) -> tuple[str, int]:
    """Return `(redacted_text, replacement_count)` masking any detected credentials."""
    if not text:
        return text, 0
    total = 0
    out = text
    for label, pattern in _SECRET_PATTERNS:
        if label == "bearer_header":
            def _rep_bearer(m: re.Match[str]) -> str:
                nonlocal total
                total += 1
                return f"{m.group(1)}<REDACTED:{label}>"

            out = pattern.sub(_rep_bearer, out)
        elif label == "kv_secret":
            def _rep_kv(m: re.Match[str]) -> str:
                nonlocal total
                val = m.group(2)
                if val.startswith("<REDACTED") or val.startswith("${"):
                    return m.group(0)
                total += 1
                return f"{m.group(1)}<REDACTED:{label}>{m.group(3)}"

            out = pattern.sub(_rep_kv, out)
        else:
            def _rep(m: re.Match[str]) -> str:
                nonlocal total
                total += 1
                return f"<REDACTED:{label}>"

            out = pattern.sub(_rep, out)
    return out, total
