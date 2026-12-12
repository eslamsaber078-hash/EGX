"""Single-user API protection.

Writes, admin actions and settings (plus the personal portfolio) require an
``X-API-Key`` header that matches ``API_AUTH_TOKEN``.  The token comes only from
the environment; it is never logged.  When no token is configured the protected
surface fails closed with 503 so the API can never be exposed unauthenticated.
"""
from __future__ import annotations

import secrets

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.core.config import get_settings

PUBLIC_PATHS = {"/api/health"}
PROTECTED_READ_PREFIXES = ("/api/settings", "/api/portfolio")


def is_protected(method: str, path: str) -> bool:
    if path in PUBLIC_PATHS:
        return False
    if not (path == "/api" or path.startswith("/api/")):
        return False
    if method in ("GET", "HEAD", "OPTIONS"):
        return path.startswith(PROTECTED_READ_PREFIXES)
    return True


def configured_token() -> str:
    """The active API token, never logged.  Empty means the API fails closed."""
    return get_settings().api_auth_token.get_secret_value()


def token_matches(provided: str | None) -> bool:
    expected = configured_token()
    return bool(expected) and bool(provided) and secrets.compare_digest(provided, expected)


class ApiKeyMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if request.method == "OPTIONS" or not is_protected(request.method, request.url.path):
            return await call_next(request)
        expected = configured_token()
        if not expected:
            return JSONResponse({"detail": "API token is not configured on the server"}, status_code=503)
        provided = request.headers.get("X-API-Key", "")
        if not expected or not provided or not secrets.compare_digest(provided, expected):
            return JSONResponse({"detail": "Unauthorized"}, status_code=401)
        return await call_next(request)
