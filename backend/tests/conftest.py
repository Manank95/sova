import copy
import os
import socket
import uuid

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, with_loader_criteria

DB_URL = os.environ.get(
    "SOVA_DATABASE_URL",
    "postgresql+psycopg://sova:sova@localhost:5433/sova",
)
os.environ.setdefault("SOVA_DATABASE_URL", DB_URL)

# One engine (and its small pool) for the whole run: building an engine and a fresh
# connection per test was ~3 s of the suite.
ENGINE = create_engine(DB_URL)


def _db_available() -> bool:
    try:
        with ENGINE.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


DB_AVAILABLE = _db_available()

# Integration tests skip without a DB for convenience, but CI and `make test`
# set SOVA_REQUIRE_DB=1 so a down database fails loudly instead of
# producing a green-but-hollow run.
if os.environ.get("SOVA_REQUIRE_DB") == "1" and not DB_AVAILABLE:
    raise RuntimeError("SOVA_REQUIRE_DB=1 but Postgres is unreachable")

requires_db = pytest.mark.skipif(not DB_AVAILABLE, reason="Postgres not reachable")

# The dev database is shared with the running worker. A test that waits on a row lock the
# worker holds should fail with a clear error, not hang the suite.
LOCK_TIMEOUT = os.environ.get("SOVA_TEST_LOCK_TIMEOUT", "15s")


@pytest.fixture
def db_session():
    """Session inside a rolled-back outer transaction: tests never leave data."""
    connection = ENGINE.connect()
    transaction = connection.begin()
    connection.execute(text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'"))
    session = Session(bind=connection)
    # The owner's real notes (P5 M4) reach every agent's prompt; a test sees only the
    # notes it writes itself, so no prompt in a test depends on what the owner keeps.
    from sova.models import Memory

    own_rows_only(session, Memory)
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


# ------------------------------------------------------------------ no real network
_LOOPBACK = ("::1", "localhost")


class RealNetworkBlocked(RuntimeError):
    """A test tried to reach a real host. Stub the provider/chain instead."""


def _is_local(address) -> bool:
    if not isinstance(address, tuple):  # unix socket path
        return True
    host = str(address[0])
    return host in _LOOPBACK or host.startswith("127.")


@pytest.fixture(autouse=True, scope="session")
def _no_real_network():
    """Tests are offline by contract (no LLM spend, no market-data quota, no flakiness).
    Before this guard two tests reached Bedrock and Alpaca/Tiingo/Massive through jobs
    that build their own providers (ledger B37). Loopback and unix sockets stay open;
    Postgres is unaffected (libpq opens its own socket, not Python's)."""
    real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex

    def connect(self, address):
        if not _is_local(address):
            raise RealNetworkBlocked(f"test tried to connect to {address!r}")
        return real_connect(self, address)

    def connect_ex(self, address):
        if not _is_local(address):
            raise RealNetworkBlocked(f"test tried to connect to {address!r}")
        return real_connect_ex(self, address)

    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    try:
        yield
    finally:
        socket.socket.connect = real_connect
        socket.socket.connect_ex = real_connect_ex


# ------------------------------------------------------------------ sample strategies
@pytest.fixture(autouse=True, scope="session")
def _sample_strategies():
    """Facts about strategies that write reports and read the owner's notes. The strategies
    that do are in a private repository, so the shared tests of those screens bring their own
    samples; with the private folders present the real facts are the same and stay."""
    import re

    from sova.api.v1 import reports
    from sova.intelligence import memories

    day, more = r"(?P<date>\d{4}-\d{2}-\d{2})", r"(?:[.-](?P<variant>[\w.-]+))?$"
    for directory, pattern, kind, strategy in (
        ("long-term", rf"^{day}-(?P<tag>screen|monitor){more}", "long_term_{tag}", "long_term"),
        ("daily-picks", rf"^(?P<market>[A-Z]{{2,10}})-{day}{more}", "daily_picks", "daily_picks"),
        ("swing", rf"^{day}-watchlist{more}", "swing_watchlist", "qullamaggie_swing"),
    ):
        layout = reports.Layout(re.compile(pattern), kind, strategy)
        reports.LAYOUTS.setdefault(directory, layout)
    reports.CHANGE_HEADINGS.setdefault("long_term_screen", "What changed this week")
    kinds = {"long_term_screen", "long_term_monitor", "daily_picks", "swing_watchlist"}
    reports.KNOWN_KINDS = reports.KNOWN_KINDS | kinds
    for scope in ("daily_picks", "long_term"):
        memories.READERS.setdefault(scope, (scope, "strategy", "A sample reader."))


# ------------------------------------------------------------------ YAML parse cache
@pytest.fixture(autouse=True, scope="session")
def _yaml_parse_cache():
    """PyYAML's pure-Python parser took ~25 s of the suite re-reading the same seed and
    universe files (33 seed loads x 4 files, the EDGAR and picks universes). Same parser,
    same result, parsed once per distinct text; callers get their own deep copy."""
    import yaml

    real = yaml.safe_load
    cache: dict[str, object] = {}

    def safe_load(stream):
        if not isinstance(stream, str) or len(stream) < 2000:
            return real(stream)
        if stream not in cache:
            cache[stream] = real(stream)
        return copy.deepcopy(cache[stream])

    yaml.safe_load = safe_load
    try:
        yield
    finally:
        yaml.safe_load = real


# ------------------------------------------------------------------ seed pack
_SEED_IS_NOOP: dict[str, object] = {}


def _xid(session) -> str | None:
    return session.execute(text("SELECT pg_current_xact_id_if_assigned()::text")).scalar()


def seed_pack(session):
    """`run_seed(session)` for tests that only need the seed rows to exist.

    The seed is an idempotent upsert. On a database that already holds the current seed
    (the dev DB, a CI DB after `sova seed`) it writes nothing, and repeating that no-op
    was ~1 s per test. So: the first call really runs it; if that run wrote nothing in a
    transaction that had written nothing before it, the committed database already equals
    the seed files and later calls from an equally clean transaction return the first
    report. Any other case (fresh database, a test that wrote first) runs the real seed.
    Tests about the seed loader itself call `run_seed` directly."""
    from sova.knowledge.seed_loader import run_seed

    session.flush()
    clean = _xid(session) is None
    if clean and "report" in _SEED_IS_NOOP:
        return _SEED_IS_NOOP["report"]
    report = run_seed(session)
    session.flush()
    if clean and _xid(session) is None:
        _SEED_IS_NOOP["report"] = report
    return report


# ------------------------------------------------------------------ live-row isolation
def own_rows_only(session, *models) -> None:
    """From now on, every ORM SELECT of `models` in this session sees only the rows this
    session inserted itself.

    For production functions that sweep a whole table (`score_matured`,
    `embed_pending_events`, `take_messages`, the theme mapper). Unscoped they also pick up
    the live rows and UPDATE them inside the test transaction: row locks the running
    worker then waits on, and a test that waits on the worker's. Scoped, they only ever
    see - and lock - what the test made, and the test is independent of the live data
    (lessons/0008) without first rewriting it. Call it before creating the rows."""
    mine: dict[type, set] = {m: set() for m in models}

    @event.listens_for(session, "after_flush")
    def _collect(sess, _ctx):
        for obj in sess.new:
            for model, ids in mine.items():
                if isinstance(obj, model):
                    ids.add(obj.id)

    @event.listens_for(session, "do_orm_execute")
    def _scope(state):
        if state.is_select:
            state.statement = state.statement.options(
                *(
                    with_loader_criteria(model, model.id.in_(ids), include_aliases=True)
                    for model, ids in mine.items()
                )
            )


@pytest.fixture
def private_strategy(monkeypatch):
    """`private_strategy(cls, *modules)` gives a registered strategy class a per-test key
    (also set on each module's `KEY`/`STRATEGY_KEY` constant), so `ensure_strategy_row`
    creates a fresh `strategies` row inside the test transaction. Tests that flip status
    or config then never UPDATE - and so never lock - the live row the worker runs on."""
    from sova.execution import registry

    def apply(cls, *modules) -> str:
        old = cls.key
        key = f"{old}_t{uuid.uuid4().hex[:8]}"
        monkeypatch.setattr(cls, "key", key)
        monkeypatch.setitem(registry.STRATEGIES, key, cls)
        for mod in modules:
            for name in ("KEY", "STRATEGY_KEY"):
                if getattr(mod, name, None) == old:
                    monkeypatch.setattr(mod, name, key)
        return key

    return apply
