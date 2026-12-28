"""Domain exceptions. The API layer maps them to a consistent JSON error envelope."""

from __future__ import annotations

from typing import Any


class ForgeOpsError(Exception):
    code = "error"
    status_code = 400

    def __init__(self, message: str, *, details: dict[str, Any] | None = None, code: str | None = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}
        if code:
            self.code = code


class NotFoundError(ForgeOpsError):
    code = "not_found"
    status_code = 404


class ConflictError(ForgeOpsError):
    code = "conflict"
    status_code = 409


class InvalidTransitionError(ConflictError):
    code = "invalid_transition"


class ValidationFailedError(ForgeOpsError):
    code = "validation_failed"
    status_code = 422


class AuthenticationError(ForgeOpsError):
    code = "authentication_failed"
    status_code = 401


class PermissionDeniedError(ForgeOpsError):
    code = "permission_denied"
    status_code = 403


class RateLimitedError(ForgeOpsError):
    code = "rate_limited"
    status_code = 429


class ExternalServiceError(ForgeOpsError):
    code = "external_service_error"
    status_code = 502


class QueryRejectedError(ForgeOpsError):
    """SQL rejected by the SQL guard (not executed)."""

    code = "query_rejected"
    status_code = 422
