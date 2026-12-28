"""Sensitive-data masking for logs, audit records and API responses."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

SENSITIVE_KEYS = re.compile(
    r"(pass(word|wd)?|secret|token|api[_-]?key|authorization|credential|signature|private[_-]?key|cookie)",
    re.IGNORECASE,
)
MASK = "***MASKED***"

# Patterns masked inside free text.
_TEXT_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # key=value / key: value pairs for sensitive keys
    (re.compile(r"(?i)\b(password|passwd|secret|token|api[_-]?key)\b(\s*[=:]\s*)([^\s,;&\"']+)"), r"\1\2" + MASK),
    # bearer tokens
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{12,}"), "Bearer " + MASK),
    # Anthropic style keys
    (re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}"), MASK),
    # credentials inside connection URLs: scheme://user:password@host
    (re.compile(r"(\w+://[^:/\s]+:)([^@\s]+)(@)"), r"\1" + MASK + r"\3"),
]


def mask_text(text: str) -> str:
    for pattern, repl in _TEXT_PATTERNS:
        text = pattern.sub(repl, text)
    return text


def mask_value(key: str, value: Any) -> Any:
    if SENSITIVE_KEYS.search(key):
        return MASK if value not in (None, "") else value
    return mask_data(value)


def mask_data(value: Any) -> Any:
    """Recursively mask dict values whose keys look sensitive, and secrets inside strings."""
    if isinstance(value, Mapping):
        return {k: mask_value(str(k), v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [mask_data(v) for v in value]
    if isinstance(value, str):
        return mask_text(value)
    return value


def mask_email(email: str | None) -> str | None:
    """j.doe@example.com -> j***@example.com (used for partner-viewer facing output)."""
    if not email or "@" not in email:
        return email
    local, _, domain = email.partition("@")
    return f"{local[:1]}***@{domain}"
