from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from sqlalchemy import MetaData, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from sova.config import get_settings

# Deterministic constraint names so Alembic migrations stay stable across machines.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


_engine = None
_session_factory = None


def get_engine():
    global _engine
    if _engine is None:
        _engine = create_engine(get_settings().database_url, pool_pre_ping=True)
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    global _session_factory
    if _session_factory is None:
        _session_factory = sessionmaker(bind=get_engine(), expire_on_commit=False)
    return _session_factory


# A statement limit for the sessions opened in this context, in milliseconds; None: none.
# Only the API sets it, for its reads (sova.api.read_limits); everything else runs unlimited.
STATEMENT_TIMEOUT_MS: ContextVar[int | None] = ContextVar("sova_statement_timeout_ms", default=None)


@contextmanager
def statement_timeout(ms: int | None) -> Iterator[None]:
    """Sessions opened inside this block run each transaction with `SET LOCAL
    statement_timeout` (so the pooled connection is clean again after it)."""
    token = STATEMENT_TIMEOUT_MS.set(ms)
    try:
        yield
    finally:
        STATEMENT_TIMEOUT_MS.reset(token)


def _limit_statements(session: Session, ms: int) -> None:
    @event.listens_for(session, "after_begin")
    def _set_local(_session, _transaction, connection) -> None:
        connection.exec_driver_sql(f"SET LOCAL statement_timeout = {int(ms)}")


@contextmanager
def session_scope() -> Iterator[Session]:
    session = get_session_factory()()
    limit = STATEMENT_TIMEOUT_MS.get()
    if limit:
        _limit_statements(session, limit)
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
