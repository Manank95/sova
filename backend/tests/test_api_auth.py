"""API access gate (sova.api.auth) and the app factory: `SOVA_API_AUTH=none` (default) leaves
the API open on loopback; `token` demands `Authorization: Bearer <SOVA_API_TOKEN>` on /api/*
while /health, /version and non-API paths stay open; token mode without a token fails closed;
CORS origins come from Settings. No database needed (routes that avoid it are used)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from sova.api import auth
from sova.api.main import app as module_app
from sova.api.main import create_app
from sova.config import Settings
from tests.conftest import requires_db  # noqa: E402


def _settings(**kw) -> Settings:
    return Settings(_env_file=None, **kw)


@requires_db
def test_default_mode_is_none_and_open():
    s = _settings()
    assert s.api_auth == "none" and s.api_token == ""
    client = TestClient(create_app(s))
    assert client.get("/version").json()["mode"] == "paper"
    assert client.get("/api/v1/markets/sessions").status_code == 200  # no token, no 401


@requires_db
def test_module_level_app_is_the_factory_output():
    client = TestClient(module_app)
    assert client.get("/version").json()["mode"] == "paper"
    assert client.get("/api/v1/markets/sessions").status_code == 200
    assert client.get("/docs").status_code == 200


@requires_db
def test_token_mode_gates_api_routes_only():
    client = TestClient(create_app(_settings(api_auth="token", api_token="s3cret-token")))
    denied = client.get("/api/v1/markets/sessions")
    assert denied.status_code == 401
    assert denied.json() == {"detail": "unauthorized"}
    assert denied.headers["www-authenticate"] == "Bearer"
    path = "/api/v1/markets/sessions"
    assert client.get(path, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get(path, headers={"Authorization": "Basic s3cret-token"}).status_code == 401
    ok = client.get(path, headers={"Authorization": "Bearer s3cret-token"})
    assert ok.status_code == 200
    # liveness and non-API paths stay open for probes and the dashboard bundle
    assert client.get("/version").status_code == 200
    assert client.get("/health").status_code == 200
    assert client.get("/docs").status_code == 200


def test_token_mode_without_token_fails_closed():
    with pytest.raises(ValueError, match="SOVA_API_TOKEN"):
        create_app(_settings(api_auth="token", api_token=""))
    with pytest.raises(ValueError, match="SOVA_API_TOKEN"):
        create_app(_settings(api_auth="token", api_token="   "))
    with pytest.raises(ValueError, match="SOVA_API_AUTH"):
        create_app(_settings(api_auth="oidc"))
    with pytest.raises(ValueError):
        auth.BearerTokenMiddleware(lambda *a: None, token="")


def test_protected_and_token_parsing():
    assert auth.protected("/api/v0/summary") and auth.protected("/api/anything")
    assert not auth.protected("/health") and not auth.protected("/version")
    assert (
        not auth.protected("/")
        and not auth.protected("/assets/app.js")
        and not auth.protected("/api")
    )
    assert auth.token_from_headers([(b"authorization", b"Bearer abc")]) == "abc"
    assert auth.token_from_headers([(b"Authorization", b"bearer  abc ")]) == "abc"
    assert auth.token_from_headers([(b"authorization", b"Basic abc")]) is None
    assert auth.token_from_headers([(b"authorization", b"Bearer ")]) is None
    assert auth.token_from_headers([(b"x-other", b"Bearer abc")]) is None
    mw = auth.BearerTokenMiddleware(lambda *a: None, token="t")
    assert mw.allows("/api/v0/x", [(b"authorization", b"Bearer t")])
    assert not mw.allows("/api/v0/x", [(b"authorization", b"Bearer T")])
    assert mw.allows("/health", []) and mw.allows("/", [])


def test_cors_origins_come_from_settings():
    client = TestClient(create_app(_settings(cors_origins=["https://app.example.com"])))
    resp = client.options(
        "/api/v1/markets/sessions",
        headers={
            "Origin": "https://app.example.com",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert resp.status_code == 200
    assert resp.headers["access-control-allow-origin"] == "https://app.example.com"
    other = client.options(
        "/api/v1/markets/sessions",
        headers={"Origin": "https://evil.example.com", "Access-Control-Request-Method": "GET"},
    )
    assert "access-control-allow-origin" not in other.headers


def test_env_example_documents_the_gate():
    from pathlib import Path

    text = (Path(__file__).resolve().parents[2] / ".env.example").read_text()
    assert "SOVA_API_AUTH=none" in text and "SOVA_API_TOKEN=" in text


def test_token_mode_lets_cors_preflight_through_and_rejects_non_ascii_credentials():
    """OPTIONS carries no credentials by design, so CORSMiddleware must still answer the
    preflight in token mode (a dashboard on another origin is one setting away); a non-ASCII
    bearer value is a plain 401, never a TypeError/500."""
    client = TestClient(
        create_app(
            _settings(
                api_auth="token",
                api_token="s3cret-token",
                cors_origins=["http://localhost:5173"],
            )
        )
    )
    pre = client.options(
        "/api/v1/markets/sessions",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert pre.status_code == 200
    assert pre.headers.get("access-control-allow-origin") == "http://localhost:5173"
    # a plain OPTIONS (no preflight headers) exposes nothing
    assert client.options("/api/v1/markets/sessions").status_code in (401, 405)
    # still gated for the real request
    assert client.get("/api/v1/markets/sessions").status_code == 401

    from sova.api.auth import BearerTokenMiddleware

    mw = BearerTokenMiddleware(lambda *a: None, token="s3cret-token")
    assert mw.allows("/api/v0/x", [(b"authorization", b"Bearer t\xff\xfek")]) is False
    assert mw.allows("/api/v0/x", [(b"authorization", b"Bearer s3cret-token")]) is True
    # a non-ASCII token round-trips (client sends UTF-8, the server sees latin-1 text)
    mw2 = BearerTokenMiddleware(lambda *a: None, token="tøken")
    assert mw2.allows("/api/v0/x", [(b"authorization", b"Bearer " + "tøken".encode())]) is True
