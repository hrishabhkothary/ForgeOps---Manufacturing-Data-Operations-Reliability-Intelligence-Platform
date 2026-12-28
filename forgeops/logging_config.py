"""Structured logging configuration.

* ``console`` format: readable single-line records for local development.
* ``json`` format: one JSON object per line, suitable for log shipping.

Every record passes through :class:`SensitiveDataFilter`, which masks values that
look like credentials (passwords, tokens, API keys, authorization headers).
"""

from __future__ import annotations

import contextvars
import json
import logging
import sys
from datetime import UTC, datetime

from forgeops.common.masking import mask_text

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")

_CONFIGURED = False


class SensitiveDataFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - malformed log call
            return True
        masked = mask_text(message)
        if masked != message:
            record.msg = masked
            record.args = ()
        record.request_id = request_id_var.get()
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", "-"),
        }
        for key in ("event", "partner", "integration", "tool", "duration_ms", "status_code"):
            if hasattr(record, key):
                payload[key] = getattr(record, key)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


class CurrentStderrHandler(logging.StreamHandler):
    """Writes each record to the *current* ``sys.stderr``.

    A plain ``StreamHandler(sys.stderr)`` keeps the stream object it was created with; when a host replaces
    ``sys.stderr`` (test runners capture output per test and close the old stream) later records would fail with
    "I/O operation on closed file". In a normal process ``sys.stderr`` never changes, so behaviour is identical.
    """

    def __init__(self) -> None:
        super().__init__(sys.stderr)

    @property
    def stream(self):  # type: ignore[override]
        return sys.stderr

    @stream.setter
    def stream(self, _value) -> None:  # the stream is always looked up at write time
        pass


def configure_logging(level: str | None = None, fmt: str | None = None, stream=None) -> None:
    """Configure root logging once. Logs go to stderr (stdout is reserved for MCP stdio)."""
    global _CONFIGURED
    from forgeops.config import get_settings

    settings = get_settings()
    level = level or settings.log_level
    fmt = fmt or settings.log_format
    handler = logging.StreamHandler(stream) if stream is not None else CurrentStderrHandler()
    handler.addFilter(SensitiveDataFilter())
    if fmt == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)-7s %(name)s [%(request_id)s] %(message)s", "%H:%M:%S")
        )
    root = logging.getLogger()
    if _CONFIGURED:
        for h in list(root.handlers):
            root.removeHandler(h)
    root.addHandler(handler)
    root.setLevel(level)
    # Quieten chatty libraries.
    for noisy in (
        "httpx",
        "httpcore",
        "httpx2",
        "httpcore2",
        "watchdog",
        "urllib3",
        "anthropic._base_client",
        "alembic.runtime.plugins",  # one line per autogenerate plugin on every import
    ):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    _CONFIGURED = True
