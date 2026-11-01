"""Optional bearer-token gate for the API (`SOVA_API_AUTH=token`, `SOVA_API_TOKEN=...`).

Self-hosted default is `SOVA_API_AUTH=none`: the API binds loopback only and the single
user is the machine's owner. The managed/hosted shape (docs/design/deployment-shapes.md)
puts a real login in front of the same routes; this middleware is the seam it plugs into
- one place that decides whether a request may reach `/api/*`.

Pure ASGI (no BaseHTTPMiddleware): it inspects the `Authorization` header and either
passes the scope through untouched or answers 401 itself. Liveness routes (`/health`,
`/version`) and the dashboard's static files stay open - a load balancer must be able to
probe the process, and the bundle is public content; everything under `/api/` needs
`Authorization: Bearer <token>`. Tokens are compared with `hmac.compare_digest`.
"""

from __future__ import annotations

import hmac
import json
from collections.abc import Iterable

from sova.config import Settings

AUTH_MODES = ("none", "token")
OPEN_PATHS = ("/health", "/version")
PROTECTED_PREFIX = "/api/"


def protected(path: str, *, open_paths: Iterable[str] = OPEN_PATHS) -> bool:
    """True when `path` needs a token: everything under /api/ except the open liveness
    routes (which never carry data)."""
    if path in open_paths:
        return False
    return path.startswith(PROTECTED_PREFIX)


def token_from_headers(headers: Iterable[tuple[bytes, bytes]]) -> str | None:
    for name, value in headers:
        if name.lower() == b"authorization":
            scheme, _, credential = value.decode("latin-1").strip().partition(" ")
            if scheme.lower() == "bearer" and credential.strip():
                return credential.strip()
            return None
    return None


class BearerTokenMiddleware:
    def __init__(self, app, token: str):
        if not token:
            raise ValueError("SOVA_API_AUTH=token needs a non-empty SOVA_API_TOKEN")
        self.app = app
        self._token = token

    def allows(self, path: str, headers: Iterable[tuple[bytes, bytes]]) -> bool:
        if not protected(path):
            return True
        presented = token_from_headers(headers)
        if presented is None:
            return False
        # Header values arrive latin-1 decoded; compare bytes so a non-ASCII credential is a
        # plain mismatch (401), never a TypeError (500).
        return hmac.compare_digest(
            presented.encode("latin-1", "replace"), self._token.encode("utf-8")
        )

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("method") == "OPTIONS":
            # CORS preflight carries no credentials by design; let CORSMiddleware answer it.
            # A plain OPTIONS reaches the router and gets 405 — no data is exposed.
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http" or self.allows(scope.get("path", ""), scope.get("headers", ())):
            await self.app(scope, receive, send)
            return
        body = json.dumps({"detail": "unauthorized"}).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"www-authenticate", b"Bearer"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})


def validate_auth_settings(settings: Settings) -> None:
    """Fail closed at startup: an unknown mode or token mode without a token refuses to
    build the app rather than serving unauthenticated."""
    mode = (getattr(settings, "api_auth", "none") or "none").lower()
    if mode not in AUTH_MODES:
        raise ValueError(f"SOVA_API_AUTH must be one of {AUTH_MODES}, got {mode!r}")
    if mode == "token" and not (getattr(settings, "api_token", "") or "").strip():
        raise ValueError("SOVA_API_AUTH=token needs SOVA_API_TOKEN set (a long random string)")
