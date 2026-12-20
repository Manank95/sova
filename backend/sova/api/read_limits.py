"""A statement limit for the API's reads (P5 M6, `Settings.api_statement_timeout_ms`).

A pure ASGI middleware: for a GET or HEAD request it sets `sova.db.STATEMENT_TIMEOUT_MS`, so
every session the handler opens (`sova.db.session_scope`, also in the threadpool, which
copies the context) runs with `SET LOCAL statement_timeout`. Anything else (mutations, the
chat stream, which is a POST) and every process that is not the API (the worker, the CLI,
migrations) is not limited."""

from __future__ import annotations

from sova.db import STATEMENT_TIMEOUT_MS

READ_METHODS = ("GET", "HEAD")


class ReadTimeoutMiddleware:
    def __init__(self, app, ms: int):
        self.app = app
        self.ms = int(ms)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or self.ms <= 0 or scope.get("method") not in READ_METHODS:
            await self.app(scope, receive, send)
            return
        token = STATEMENT_TIMEOUT_MS.set(self.ms)
        try:
            await self.app(scope, receive, send)
        finally:
            STATEMENT_TIMEOUT_MS.reset(token)
