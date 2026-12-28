"""Request id propagation, access logging and security headers."""

from __future__ import annotations

import logging
import re
import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from forgeops.logging_config import request_id_var

log = logging.getLogger("forgeops.access")
_SAFE_ID = re.compile(r"^[A-Za-z0-9_\-]{6,64}$")

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


class RequestContextMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        incoming = request.headers.get("X-Request-ID", "")
        rid = incoming if _SAFE_ID.match(incoming) else uuid.uuid4().hex[:16]
        token = request_id_var.set(rid)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        finally:
            request_id_var.reset(token)
        duration = int((time.perf_counter() - started) * 1000)
        response.headers["X-Request-ID"] = rid
        for key, value in SECURITY_HEADERS.items():
            if key == "Cache-Control" and request.url.path.startswith(("/docs", "/redoc", "/openapi")):
                continue
            response.headers.setdefault(key, value)
        if not request.url.path.startswith("/api/v1/health"):
            log.info("%s %s -> %s (%d ms) [%s]", request.method, request.url.path, response.status_code, duration, rid)
        return response
