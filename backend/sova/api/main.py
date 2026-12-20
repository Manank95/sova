"""The Sova API. Routes live on `router`; `create_app(settings)` assembles an application
(CORS origins from `SOVA_CORS_ORIGINS`, the optional bearer-token gate from
`SOVA_API_AUTH` / `SOVA_API_TOKEN` - sova.api.auth). `app` is the module-level instance
uvicorn serves (`sova api`, the compose `api` service); `sova gateway` mounts the built
dashboard onto a fresh one (sova.gateway.build_app). Nothing here touches the file system
outside `Settings.data_dir` / the report directories, and every setting comes from the
environment, so the same code serves the self-hosted and the managed shape
(docs/design/deployment-shapes.md)."""

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

import sova
from sova.config import Settings, get_settings
from sova.db import session_scope

router = APIRouter()


def create_app(settings: Settings | None = None) -> FastAPI:
    """A FastAPI application with every route and the middleware the settings ask for.
    Raises `ValueError` (fail closed) when `SOVA_API_AUTH=token` has no token."""
    from fastapi.middleware.gzip import GZipMiddleware
    from sqlalchemy.exc import OperationalError

    from sova.api.auth import BearerTokenMiddleware, validate_auth_settings
    from sova.api.read_limits import ReadTimeoutMiddleware, read_took_too_long

    s = settings or get_settings()
    validate_auth_settings(s)
    application = FastAPI(title="Sova", version=sova.__version__)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=list(s.cors_origins),
        allow_methods=["*"],
        allow_headers=["*"],
    )
    if (getattr(s, "api_auth", "none") or "none").lower() == "token":
        application.add_middleware(BearerTokenMiddleware, token=s.api_token.strip())
    # P5 M6: reads run under a statement limit, and answers are compressed when the client
    # accepts it (a graph is ~900 KB of JSON). Starlette never compresses text/event-stream,
    # so the activity and chat streams are sent as they are.
    application.add_middleware(ReadTimeoutMiddleware, ms=s.api_statement_timeout_ms)
    # A read the limit cancels: 503 with one sentence, never the statement.
    application.add_exception_handler(OperationalError, read_took_too_long)
    application.add_middleware(GZipMiddleware, minimum_size=1024)
    application.include_router(router)
    return application


@router.get("/version")
def version() -> dict:
    return {"name": "sova", "version": sova.__version__, "mode": "paper"}


@router.get("/health")
def health() -> dict:
    try:
        with session_scope() as session:
            session.execute(text("SELECT 1"))
        return {"status": "ok", "database": "up"}
    except Exception as exc:  # pragma: no cover - depends on environment
        return {"status": "degraded", "database": f"down: {type(exc).__name__}"}


# `/api/v0/*` (the pre-dashboard routes: summary, events/recent, sources, predictions,
# calibration, calendar, cost, reports/*, decision/compare, forecast/*) was removed in P5 M7:
# the dashboard reads `/api/v1` only. What they served is under `/api/v1` with a principal
# (`/events`, `/sources`, `/predictions`, `/calibration`, `/markets/sessions`, `/reports`,
# `/ops/cost`, `/ops/forecast/*`); the Jev shadow comparison stays a CLI command
# (`sova decision compare`). `/health` and `/version` above stay open and carry no data.


app = create_app()

# --- /api/v1 (sova/api/v1; docs/design/p5-dashboard-plan.md): the identity-scoped API of
# the P5 dashboard. Appended so the routes above stay untouched.
from sova.api.v1 import router as _v1_router  # noqa: E402

# `app` includes `router` by reference, so one include serves both the module-level app and
# every later create_app(); a second include on `app` would register each route twice.
router.include_router(_v1_router)
