"""Provider interface for live (LLM-backed) investigations."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

from forgeops.resolveiq.tools import ToolCallRecord


class ProviderError(Exception):
    """A live provider failed; ``kind`` is a stable category shown to the analyst."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind
        self.message = message


class LiveInvestigator(Protocol):
    name: str
    model: str

    def investigate(self, question: str, context: str,
                    call_tool: Callable[[str, dict[str, Any]], ToolCallRecord]) -> tuple[dict[str, Any], dict[str, Any]]:
        """Run the agentic loop. Returns (final JSON answer, usage statistics)."""
        ...
