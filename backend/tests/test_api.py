from fastapi.testclient import TestClient

from sova.api.main import app
from tests.conftest import requires_db

client = TestClient(app)


def test_version_reports_paper_mode():
    resp = client.get("/version")
    assert resp.status_code == 200
    body = resp.json()
    assert body["name"] == "sova"
    assert body["mode"] == "paper"


@requires_db
def test_health_reports_database_up():
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "database": "up"}


def test_api_v0_is_gone_and_liveness_stays():
    """P5 M7: every `/api/v0/*` route was removed (the dashboard reads `/api/v1`); the two
    open liveness routes stay. No route of the app sits under `/api/v0`."""
    for path in (
        "/api/v0/summary",
        "/api/v0/events/recent",
        "/api/v0/sources",
        "/api/v0/predictions",
        "/api/v0/calibration",
        "/api/v0/calendar",
        "/api/v0/cost",
        "/api/v0/reports/long-term",
        "/api/v0/reports/daily-picks",
        "/api/v0/decision/compare",
        "/api/v0/forecast/compare",
        "/api/v0/forecast/gate",
    ):
        assert client.get(path).status_code == 404, path
    paths = set(app.openapi()["paths"])
    assert not [p for p in paths if p.startswith("/api/v0")]
    assert {"/health", "/version"} <= paths
    # Everything else the app serves is under /api/v1, behind a principal.
    assert all(p.startswith("/api/v1/") for p in paths - {"/health", "/version"})
