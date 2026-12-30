"""Read-tier tools: one per question the dashboard's screens answer. Each calls the
service function its REST route calls, with the caller's principal, and states the
route's section in `need`. Nothing here has an effect.

`output_untrusted` is set wherever a result can carry fetched text (headlines, feed
error messages, report bodies) or model-written text derived from it (theme titles,
claims, rationales, decision reasons).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from pydantic import Field
from sqlalchemy.orm import Session

from sova.api.v1 import (
    access,
    activity,
    audit_chain,
    controls,
    desk,
    news,
    ops,
    reports,
    rows,
    search,
    theme_views,
)
from sova.api.v1 import calls as call_views
from sova.api.v1 import portfolio as views
from sova.api.v1 import strategies as strategy
from sova.api.v1.access import Principal
from sova.config import get_settings
from sova.tools.base import Need, NoArgs, Tool, ToolArgs, ToolError, ToolResult, ref

Limit = Field(default=15, ge=1, le=50, description="rows to return (default 15)")
Kind = Annotated[str, Field(max_length=40)]  # one name in a `kinds` list
REPORT_PART_CHARS = 40_000  # one part of a report handed to the reader


# ---------------------------------------------------------------------------- refs
def _rows(data: Any, key: str = "items") -> list[dict[str, Any]]:
    found = data.get(key) if isinstance(data, dict) else None
    return [r for r in found or [] if isinstance(r, dict)]


def _row_refs(kind: str, label: str, key: str = "items", id_field: str = "id"):
    def refs(data: Any) -> list[dict[str, Any]]:
        return [
            ref(kind, r[id_field], r.get(label), flagged=bool(r.get("needs_human_review")))
            for r in _rows(data, key)
            if r.get(id_field)
        ]

    return refs


def _trade_label(row: dict[str, Any]) -> str:
    parts = [
        row.get("strategy"),
        row.get("action") or row.get("side"),
        row.get("symbol"),
        row.get("status"),
    ]
    return " ".join(str(x) for x in parts if x)


def _trade_refs(kind: str):
    def refs(data: Any) -> list[dict[str, Any]]:
        return [ref(kind, r["id"], _trade_label(r)) for r in _rows(data) if r.get("id")]

    return refs


def _call_label(row: dict[str, Any]) -> str:
    parts = [row.get("agent") or row.get("strategy"), row.get("symbol"), row.get("direction")]
    return " ".join(str(x) for x in parts if x) or str(row.get("claim") or "")


def _call_refs(data: Any) -> list[dict[str, Any]]:
    return [ref("prediction", r["id"], _call_label(r)) for r in _rows(data) if r.get("id")]


def _strategy_refs(data: Any) -> list[dict[str, Any]]:
    found = data if isinstance(data, list) else _rows(data, "rows")
    out = []
    for r in found:
        key = r.get("key") or r.get("strategy")
        if key:
            out.append(ref("strategy", key, r.get("name") or key))
    return out


def _one(kind: str, id_field: str, label: str):
    def refs(data: Any) -> list[dict[str, Any]]:
        if not isinstance(data, dict) or not data.get(id_field):
            return []
        return [
            ref(
                kind,
                data[id_field],
                data.get(label),
                flagged=bool(data.get("needs_human_review")),
            )
        ]

    return refs


def _positions_refs(data: Any) -> list[dict[str, Any]]:
    out = []
    for group in _rows(data, "groups"):
        for r in _rows(group, "rows"):
            if r.get("symbol"):
                out.append(ref("instrument", r["symbol"], f"{r.get('strategy', '')} {r['symbol']}"))
    return out


# ------------------------------------------------------------------------ the book
def _book(session: Session, p: Principal):
    return access.portfolio_for(session, p)


def book_summary(session: Session, p: Principal, args: NoArgs) -> ToolResult:
    return ToolResult(desk.summary(session, p, _book(session, p)))


def portfolio_summary(session: Session, p: Principal, args: NoArgs) -> ToolResult:
    return ToolResult(views.summary(session, p, _book(session, p)))


def strategies_board(session: Session, p: Principal, args: NoArgs) -> ToolResult:
    return ToolResult(desk.strategy_board(session, p, _book(session, p)))


class StrategyKey(ToolArgs):
    strategy: str = Field(max_length=100, description="strategy key, as strategies_board lists it")


def strategy_detail(session: Session, p: Principal, args: StrategyKey) -> ToolResult:
    return ToolResult(strategy.detail(session, p, _book(session, p), args.strategy, get_settings()))


class StrategyPerformanceArgs(StrategyKey):
    range: Literal["1w", "1m", "3m", "6m", "1y", "all"] = "3m"


def strategy_performance(
    session: Session, p: Principal, args: StrategyPerformanceArgs
) -> ToolResult:
    out = strategy.performance(session, p, _book(session, p), args.strategy, args.range)
    return ToolResult(out, notes=["the curve itself is left out; these are its statistics"])


def strategy_spec(session: Session, p: Principal, args: StrategyKey) -> ToolResult:
    return ToolResult(strategy.spec(session, args.strategy))


class PositionsArgs(ToolArgs):
    strategy: str | None = Field(default=None, max_length=100, description="one strategy only")
    group: Literal["strategy", "market", "currency"] = "strategy"


def positions(session: Session, p: Principal, args: PositionsArgs) -> ToolResult:
    portfolio = _book(session, p)
    if args.strategy:
        return ToolResult(strategy.positions(session, p, portfolio, args.strategy))
    return ToolResult(views.positions(session, p, portfolio, args.group))


class TradeRowsArgs(ToolArgs):
    strategy: str | None = Field(default=None, max_length=100)
    symbol: str | None = Field(default=None, max_length=64)
    status: str | None = Field(default=None, max_length=30)
    limit: int = Limit


def decisions(session: Session, p: Principal, args: TradeRowsArgs) -> ToolResult:
    """Each decision carries about eighteen risk checks, most of them passed. The model
    gets the ones that failed in full and a count of the rest."""
    sid = strategy.strategy_id_for(session, args.strategy)
    page = rows.decisions_page(session, p, sid, args.symbol, args.status, None, args.limit)
    data = page.model_dump(mode="json")
    for row in data["items"]:
        checks = row.get("risk_checks") or []
        row["risk_checks"] = [c for c in checks if not c.get("passed")]
        row["checks_passed"] = len(checks) - len(row["risk_checks"])
    return ToolResult(
        data, notes=["risk_checks lists the failed checks; checks_passed counts the rest"]
    )


def orders(session: Session, p: Principal, args: TradeRowsArgs) -> ToolResult:
    sid = strategy.strategy_id_for(session, args.strategy)
    return ToolResult(rows.orders_page(session, p, sid, args.symbol, args.status, None, args.limit))


class FillsArgs(ToolArgs):
    strategy: str | None = Field(default=None, max_length=100)
    symbol: str | None = Field(default=None, max_length=64)
    limit: int = Limit


def fills(session: Session, p: Principal, args: FillsArgs) -> ToolResult:
    sid = strategy.strategy_id_for(session, args.strategy)
    return ToolResult(rows.fills_page(session, p, sid, args.symbol, None, args.limit))


def allocations(session: Session, p: Principal, args: NoArgs) -> ToolResult:
    return ToolResult(views.allocations(session, p, _book(session, p)))


class ExposureArgs(ToolArgs):
    by: Literal["strategy", "market", "currency", "theme", "instrument"] = "strategy"


def exposure(session: Session, p: Principal, args: ExposureArgs) -> ToolResult:
    return ToolResult(views.exposure(session, p, _book(session, p), args.by))


def risk_limits(session: Session, p: Principal, args: NoArgs) -> ToolResult:
    return ToolResult(
        controls.risk_limits(session, _book(session, p), history=10),
        notes=["read only: risk limits and allocation bounds cannot be changed or proposed here"],
    )


def attention(session: Session, p: Principal, args: NoArgs) -> ToolResult:
    return ToolResult(desk.attention(session, p, get_settings()))


# --------------------------------------------------------------------------- calls
class ScoreboardArgs(ToolArgs):
    by: Literal["agent", "strategy"] = "agent"
    since_days: int | None = Field(default=None, ge=1, le=730)
    market: str | None = Field(default=None, max_length=40)


def _since(days: int | None) -> datetime | None:
    return datetime.now(UTC) - timedelta(days=days) if days else None


def scoreboard(session: Session, p: Principal, args: ScoreboardArgs) -> ToolResult:
    return ToolResult(
        call_views.scoreboard(session, p, args.by, _since(args.since_days), args.market)
    )


class CalibrationArgs(ToolArgs):
    agent: str | None = Field(default=None, max_length=100)
    strategy: str | None = Field(default=None, max_length=100)
    since_days: int | None = Field(default=None, ge=1, le=730)
    market: str | None = Field(default=None, max_length=40)


def calibration(session: Session, p: Principal, args: CalibrationArgs) -> ToolResult:
    return ToolResult(
        call_views.calibration(
            session, p, args.agent, args.strategy, _since(args.since_days), args.market
        )
    )


class PredictionsArgs(ToolArgs):
    status: str | None = Field(default=None, max_length=20, description="open, scored, ...")
    agent: str | None = Field(default=None, max_length=100)
    strategy: str | None = Field(default=None, max_length=100)
    symbol: str | None = Field(default=None, max_length=64)
    market: str | None = Field(default=None, max_length=40)
    direction: str | None = Field(default=None, max_length=10)
    theme: str | None = Field(default=None, max_length=60, description="theme id")
    order: Literal["registered_desc", "horizon_asc"] = "registered_desc"
    limit: int = Limit


def predictions(session: Session, p: Principal, args: PredictionsArgs) -> ToolResult:
    return ToolResult(
        call_views.predictions_page(
            session,
            p,
            status=args.status,
            agent=args.agent,
            strategy=args.strategy,
            symbol=args.symbol,
            market=args.market,
            direction=args.direction,
            theme=args.theme,
            order=args.order,
            limit=args.limit,
        )
    )


class RowId(ToolArgs):
    id: str = Field(max_length=60, description="the row id (a UUID)")


def prediction_detail(session: Session, p: Principal, args: RowId) -> ToolResult:
    return ToolResult(call_views.prediction_detail(session, p, args.id))


# -------------------------------------------------------------------------- themes
class ThemesArgs(ToolArgs):
    status: Literal["active", "dormant", "all"] = "active"
    q: str | None = Field(default=None, max_length=200, description="text to match")


def themes(session: Session, p: Principal, args: ThemesArgs) -> ToolResult:
    return ToolResult(theme_views.list_themes(session, p, args.status, args.q))


def theme_detail(session: Session, p: Principal, args: RowId) -> ToolResult:
    return ToolResult(theme_views.detail(session, p, args.id))


def theme_watch(session: Session, p: Principal, args: RowId) -> ToolResult:
    return ToolResult(theme_views.watch(session, p, args.id))


class ThemeEventsArgs(RowId):
    limit: int = Limit


def theme_events(session: Session, p: Principal, args: ThemeEventsArgs) -> ToolResult:
    return ToolResult(theme_views.events_page(session, p, args.id, None, args.limit))


def _theme_event_refs(data: Any) -> list[dict[str, Any]]:
    out = []
    for row in _rows(data):
        event = row.get("event") or {}
        if event.get("id"):
            out.append(
                ref(
                    "event",
                    event["id"],
                    event.get("title"),
                    flagged=bool(row.get("needs_human_review")),
                )
            )
    return out


# ---------------------------------------------------------------------------- news
class EventsArgs(ToolArgs):
    since_hours: int | None = Field(default=None, ge=1, le=24 * 90)
    min_importance: float | None = Field(default=None, ge=0, le=1)
    theme: str | None = Field(default=None, max_length=60)
    symbol: str | None = Field(default=None, max_length=32)
    country: str | None = Field(default=None, max_length=3, description="ISO code")
    source: str | None = Field(default=None, max_length=100)
    q: str | None = Field(default=None, max_length=200, description="text in the title")
    limit: int = Limit


def events(session: Session, p: Principal, args: EventsArgs) -> ToolResult:
    since = datetime.now(UTC) - timedelta(hours=args.since_hours) if args.since_hours else None
    return ToolResult(
        news.events_page(
            session,
            p,
            get_settings(),
            since=since,
            min_importance=args.min_importance,
            theme=args.theme,
            symbol=args.symbol,
            country=args.country,
            source=args.source,
            q=args.q,
            limit=args.limit,
        )
    )


def event_detail(session: Session, p: Principal, args: RowId) -> ToolResult:
    return ToolResult(news.event_detail(session, p, get_settings(), args.id))


class TickerArgs(ToolArgs):
    limit: int = Field(default=10, ge=1, le=news.TICKER_MAX)


def ticker(session: Session, p: Principal, args: TickerArgs) -> ToolResult:
    return ToolResult(news.ticker(session, p, get_settings(), args.limit))


def sources(session: Session, p: Principal, args: NoArgs) -> ToolResult:
    return ToolResult(news.sources(session, p))


# ------------------------------------------------------------------------- reports
class ReportsIndexArgs(ToolArgs):
    kind: str | None = Field(default=None, max_length=60)
    strategy: str | None = Field(default=None, max_length=100)


def reports_index(session: Session, p: Principal, args: ReportsIndexArgs) -> ToolResult:
    found = None
    if args.strategy:
        found = strategy.get_strategy(session, args.strategy).key
    return ToolResult(reports.index(p, reports.local_store(get_settings()), args.kind, found))


def _report_refs(data: Any) -> list[dict[str, Any]]:
    return [
        ref("report", r["id"], f"{r.get('kind')} {r.get('date')}")
        for r in _rows(data)
        if r.get("id")
    ]


class ReadReportArgs(ToolArgs):
    kind: str = Field(max_length=60, description="report kind from reports_index")
    date: str = Field(max_length=10, description="YYYY-MM-DD")
    market: str | None = Field(default=None, max_length=10)
    variant: str | None = Field(default=None, max_length=80)
    question: str = Field(
        min_length=3,
        max_length=400,
        description="what to look for in the report, in one sentence",
    )
    part: int = Field(default=1, ge=1, le=50, description="which part of a long report")


def read_report(session: Session, p: Principal, args: ReadReportArgs) -> ToolResult:
    """The body never goes to a model that holds tools (the document-reader pattern,
    docs/research/skill-repos-2026-11.md): this returns the entry and, as `document`,
    one part of the text for the reader."""
    out = reports.read(
        p, reports.local_store(get_settings()), args.kind, args.date, args.market, args.variant
    )
    text = out.markdown or ""
    parts = max(1, -(-len(text) // REPORT_PART_CHARS))
    if args.part > parts:
        raise ToolError(f"this report has {parts} part(s)", code="422")
    start = (args.part - 1) * REPORT_PART_CHARS
    entry = out.model_dump(mode="json", exclude={"markdown", "changes", "changes_from"})
    entry |= {"chars": len(text), "part": args.part, "parts": parts, "question": args.question}
    notes = [f"part {args.part} of {parts}"] if parts > 1 else []
    return ToolResult(
        entry,
        refs=[ref("report", out.id, f"{out.kind} {out.date}")],
        notes=notes,
        document=text[start : start + REPORT_PART_CHARS],
    )


# ---------------------------------------------------------------------- everything
class AuditChainArgs(ToolArgs):
    kind: Literal[
        "document", "claim", "event", "prediction", "signal", "decision", "order", "fill", "lot"
    ]
    id: str = Field(max_length=60)


def audit_chain_tool(session: Session, p: Principal, args: AuditChainArgs) -> ToolResult:
    """A decision carries about eighteen risk checks and the budget keeps the first few
    of any list: the failed ones go first, so "why was it refused" survives the cut."""
    data = audit_chain.chain(session, p, args.kind, args.id).model_dump(mode="json")
    for row in data.get("decisions") or []:
        checks = row.get("risk_checks") or []
        row["risk_checks"] = sorted(checks, key=lambda c: bool(c.get("passed")))
    return ToolResult(data)


def _chain_refs(data: Any) -> list[dict[str, Any]]:
    out = []
    for kind, key, label in (
        ("event", "events", "title"),
        ("prediction", "predictions", "claim"),
        ("decision", "decisions", "reason"),
        ("order", "orders", "symbol"),
        ("fill", "fills", "symbol"),
    ):
        for r in _rows(data, key):
            if r.get("id"):
                text = _trade_label(r) if kind in ("decision", "order", "fill") else r.get(label)
                out.append(ref(kind, r["id"], text, flagged=bool(r.get("needs_human_review"))))
    return out


class ActivityArgs(ToolArgs):
    kinds: list[Kind] | None = Field(
        default=None, max_length=10, description="e.g. fill, decision.rejected, run.failed"
    )
    limit: int = Field(default=20, ge=1, le=50)


def activity_feed(session: Session, p: Principal, args: ActivityArgs) -> ToolResult:
    kinds = tuple(args.kinds) if args.kinds else None
    page = activity.page(session, p, None, args.limit, kinds)
    rows = [item.model_dump(mode="json") for item in reversed(page.items)]
    for row in rows:  # said only where it is true: a flag on a headline, not fifty "false"
        if not row.get("needs_human_review"):
            row.pop("needs_human_review", None)
    return ToolResult(rows, notes=["newest first; the last 24 hours at most"])


class SearchArgs(ToolArgs):
    q: str = Field(min_length=1, max_length=200)
    kinds: list[Kind] | None = Field(default=None, max_length=10)
    limit: int = Field(default=search.DEFAULT_LIMIT, ge=1, le=search.MAX_LIMIT)


def search_tool(session: Session, p: Principal, args: SearchArgs) -> ToolResult:
    kinds = tuple(args.kinds) if args.kinds else None
    return ToolResult(search.search(session, p, get_settings(), args.q, kinds, args.limit))


def _search_refs(data: Any) -> list[dict[str, Any]]:
    out = []
    for group in _rows(data, "groups"):
        for hit in _rows(group, "hits"):
            target = hit.get("ref") or {}
            if target.get("id"):
                out.append(
                    ref(
                        target.get("kind") or group.get("kind"),
                        target["id"],
                        hit.get("label"),
                        flagged=bool(hit.get("needs_human_review")),
                    )
                )
    return out


def market_sessions(session: Session, p: Principal, args: NoArgs) -> ToolResult:
    from sova.knowledge import calendar

    return ToolResult(calendar.status_now())


def ops_health(session: Session, p: Principal, args: NoArgs) -> ToolResult:
    return ToolResult(ops.health(session, get_settings()))


class CostArgs(ToolArgs):
    days: int = Field(default=1, ge=1, le=90, description="1 = today (UTC)")
    by: Literal["agent", "model", "day"] = "agent"


def llm_cost(session: Session, p: Principal, args: CostArgs) -> ToolResult:
    return ToolResult(ops.cost(session, get_settings(), args.days, args.by))


class ReviewQueueArgs(ToolArgs):
    kind: Literal["all", "skill_version", "param", "allocation"] = "all"


def review_queue(session: Session, p: Principal, args: ReviewQueueArgs) -> ToolResult:
    """What the weekly self-improvement review drafted and is waiting for the owner (P5
    M5): staged skill versions with their evidence, and open parameter and allocation
    proposals. Read only: activating or accepting is the owner's, in Review."""
    from sova.api.v1 import proposals, skill_review

    data: dict[str, Any] = {}
    if args.kind in ("all", "skill_version"):
        staged = []
        for row in skill_review.list_skills(session, p).items:
            if not row.staged:
                continue
            for v in skill_review.versions(session, p, row.key).items:
                if v.status != "staged":
                    continue
                d = skill_review.detail(session, p, v.id)
                staged.append(
                    {
                        "id": d.id,
                        "skill": d.skill,
                        "version": d.version,
                        "agent": d.agent,
                        "model_written": d.model_written,
                        "evaluated": d.evaluation.evaluated,
                        "change": d.evaluation.model.change,
                        "problem": d.evaluation.model.problem,
                        "facts": [f.model_dump() for f in d.evaluation.facts],
                        "judge": d.evaluation.judge,
                        "lines_added": d.diff_added,
                        "lines_removed": d.diff_removed,
                        "blocked": d.why_not,
                    }
                )
        data["skill_versions"] = staged
    for kind in ("param", "allocation"):
        if args.kind in ("all", kind):
            listed = proposals.list_proposals(session, p, kind=kind, status="proposed")
            data[f"{kind}_proposals"] = [
                item.model_dump(exclude={"request", "chat_session_id", "targets"})
                for item in listed.items
            ]
    return ToolResult(data)


def _review_refs(data: Any) -> list[dict[str, Any]]:
    out = []
    for row in (data or {}).get("skill_versions") or []:
        out.append(ref("skill_version", row["id"], f"{row['skill']} v{row['version']}"))
    for kind in ("param", "allocation"):
        for row in (data or {}).get(f"{kind}_proposals") or []:
            out.append(ref("proposal", row["id"], row.get("summary", "")))
    return out


# ------------------------------------------------------------------------ the list
def _tool(name, description, model, handler, need, untrusted=False, **kw) -> Tool:
    return Tool(
        name=name,
        description=description,
        input_model=model,
        tier="read",
        need=need,
        output_untrusted=untrusted,
        handler=handler,
        **kw,
    )


PERFORMANCE = Need(sections=("performance",))
PORTFOLIO = Need(sections=("portfolio",))
POSITIONS = Need(sections=("positions",))
CALLS = Need(sections=("calls",))
THEMES = Need(sections=("themes",))
THEMES_NEWS = Need(sections=("themes", "news"))
NEWS = Need(sections=("news",))
REPORTS = Need(sections=("reports",))
ANYONE = Need()
ADMIN = Need(admin=True)
ROW_NOISE = frozenset({"exchange", "mode", "broker", "order_type", "updated_at"})

READ_TOOLS: list[Tool] = [
    _tool(
        "book_summary",
        "The paper book now: equity, cash, reserve, day and total P&L, return, deployed "
        "share, open positions and calls, benchmark. Call this for any question about how "
        "the fund is doing overall.",
        NoArgs,
        book_summary,
        PERFORMANCE,
    ),
    _tool(
        "portfolio_summary",
        "The book in more detail than book_summary: realized and unrealized P&L, fees, "
        "deployable cash, exposure by currency.",
        NoArgs,
        portfolio_summary,
        PORTFOLIO,
    ),
    _tool(
        "strategies_board",
        "Every strategy on one board: status, allocation target and used share, P&L, "
        "return on its bucket, open positions, pending orders, last decision, call stats, "
        "flags. Call this to compare strategies or to find the best or worst one.",
        NoArgs,
        strategies_board,
        PERFORMANCE,
        untrusted=True,
        refs=_strategy_refs,
        max_chars=9000,
        row_cap=30,
        str_cap=160,
        drop=frozenset({"markets", "family", "min_pct", "max_pct"}),
    ),
    _tool(
        "strategy_detail",
        "One strategy: status, allocation, P&L, last decision with its reason, next run, "
        "evidence toward promotion, what the owner controls would do.",
        StrategyKey,
        strategy_detail,
        PERFORMANCE,
        untrusted=True,
        refs=_one("strategy", "key", "name"),
    ),
    _tool(
        "strategy_performance",
        "Statistics of one strategy over a range: return, max drawdown, hit rate, trades, "
        "turnover, fees, Sharpe when there is enough data.",
        StrategyPerformanceArgs,
        strategy_performance,
        PERFORMANCE,
        drop=frozenset({"baselines"}),
    ),
    _tool(
        "strategy_spec",
        "The written specification of a strategy (its rules, in Sova's own docs). Call "
        "this for 'how does X decide' questions.",
        StrategyKey,
        strategy_spec,
        PERFORMANCE,
        untrusted=True,  # an elicited strategy's spec is model-written from a conversation
        max_chars=9000,
        str_cap=8000,
    ),
    _tool(
        "positions",
        "Open positions, grouped by strategy, market or currency, or of one strategy: "
        "symbol, quantity, average cost, mark, value, unrealized P&L, return, weight.",
        PositionsArgs,
        positions,
        POSITIONS,
        refs=_positions_refs,
        max_chars=10000,
        row_cap=30,
        drop=frozenset(
            {
                "asset_class",
                "mark_at",
                "opened_at",
                "exchange",
                "name",
                "label",
                "value",
                "unrealized",
                "fees",
            }
        ),
    ),
    _tool(
        "decisions",
        "Trade decisions, newest first, with the reason and every risk check (which "
        "passed, which failed). Call this for 'why did it (not) trade' questions; filter "
        "by strategy, symbol or status (approved, rejected).",
        TradeRowsArgs,
        decisions,
        POSITIONS,
        untrusted=True,
        refs=_trade_refs("decision"),
        max_chars=8000,
        str_cap=300,
        drop=ROW_NOISE | {"decided_by", "signal_id"},
    ),
    _tool(
        "orders",
        "Paper orders, newest first: side, status, quantity, filled quantity, fill price.",
        TradeRowsArgs,
        orders,
        POSITIONS,
        refs=_trade_refs("order"),
        drop=ROW_NOISE,
    ),
    _tool(
        "fills",
        "Paper fills, newest first: side, quantity, price, notional, fee.",
        FillsArgs,
        fills,
        POSITIONS,
        refs=_trade_refs("fill"),
        drop=ROW_NOISE,
    ),
    _tool(
        "allocations",
        "Allocation per strategy: target, min, max, tilt and effective share, the reserve "
        "and the budget outside it.",
        NoArgs,
        allocations,
        PORTFOLIO,
        refs=_strategy_refs,
        max_chars=8000,
        row_cap=30,
        str_cap=200,
        drop=frozenset({"bounds_limits", "deployable_pct", "virtual", "locked", "name"}),
    ),
    _tool(
        "exposure",
        "Exposure of the book by strategy, market, currency, theme or instrument, with "
        "the risk cap each bar is measured against.",
        ExposureArgs,
        exposure,
        PORTFOLIO,
        untrusted=True,
    ),
    _tool(
        "risk_limits",
        "The risk limits in force and where each comes from (read only).",
        NoArgs,
        risk_limits,
        ADMIN,
        str_cap=200,
    ),
    _tool(
        "attention",
        "What needs the owner's attention now: repeated risk rejections, stale orders, "
        "failed jobs, budget, key expiry.",
        NoArgs,
        attention,
        PERFORMANCE,
        untrusted=True,
    ),
    _tool(
        "scoreboard",
        "How well the agents' or strategies' scored calls did: n, hit rate, Brier, the "
        "null baselines, the paired difference, paper P&L of followed calls. Call this "
        "for 'is agent X any good' questions.",
        ScoreboardArgs,
        scoreboard,
        CALLS,
        max_chars=9000,
        row_cap=30,
    ),
    _tool(
        "calibration",
        "Reliability bins of one agent's or strategy's scored calls: stated confidence "
        "against the hit rate observed.",
        CalibrationArgs,
        calibration,
        CALLS,
    ),
    _tool(
        "predictions",
        "The prediction ledger: registered calls with direction, confidence, horizon, "
        "status and outcome. order=horizon_asc lists the open calls maturing soonest.",
        PredictionsArgs,
        predictions,
        CALLS,
        untrusted=True,
        refs=_call_refs,
        max_chars=8000,
        str_cap=260,
        drop=frozenset({"mode"}),
    ),
    _tool(
        "prediction_detail",
        "One prediction in full: claim, rationale, falsifier, evidence events, outcome.",
        RowId,
        prediction_detail,
        CALLS,
        untrusted=True,
        refs=_one("prediction", "id", "claim"),
        str_cap=900,
    ),
    _tool(
        "themes",
        "Intelligence themes (storylines the engine follows): title, stage, event counts, "
        "watch-list hit rate, exposure, open calls.",
        ThemesArgs,
        themes,
        THEMES,
        untrusted=True,
        refs=_row_refs("theme", "title"),
        max_chars=9000,
        str_cap=240,
        drop=frozenset(
            {"first_seen_at", "attention", "cap_key", "cap_basis", "detail", "label", "ref"}
        ),
    ),
    _tool(
        "theme_detail",
        "One theme: causal chain, affected instruments, outliers, what to watch next, "
        "history links, calls and positions tied to it.",
        RowId,
        theme_detail,
        THEMES,
        untrusted=True,
        refs=_one("theme", "id", "title"),
        max_chars=9000,
        row_cap=12,
    ),
    _tool(
        "theme_watch",
        "A theme's watch list: what the analyst said to watch, and which items were hit, "
        "are open or were missed.",
        RowId,
        theme_watch,
        THEMES_NEWS,
        untrusted=True,
    ),
    _tool(
        "theme_events",
        "The events (headlines) attached to a theme, newest first.",
        ThemeEventsArgs,
        theme_events,
        THEMES_NEWS,
        untrusted=True,
        refs=_theme_event_refs,
    ),
    _tool(
        "events",
        "The triaged news stream, newest first: headline, importance, market relevance, "
        "affected symbols, triage's reason, theme, what the research queue did with it.",
        EventsArgs,
        events,
        NEWS,
        untrusted=True,
        refs=_row_refs("event", "title"),
        max_chars=9000,
        str_cap=260,
        drop=frozenset(
            {"discovered_at", "triaged_at", "prescore", "sources", "affected_entities", "tags"}
        ),
    ),
    _tool(
        "event_detail",
        "One event: its documents, claims, linked entities, predictions made on it and its themes.",
        RowId,
        event_detail,
        NEWS,
        untrusted=True,
        refs=_one("event", "id", "title"),
        max_chars=8000,
        row_cap=10,
    ),
    _tool(
        "ticker",
        "The few most important recent headlines.",
        TickerArgs,
        ticker,
        NEWS,
        untrusted=True,
        refs=_row_refs("event", "title"),
    ),
    _tool(
        "sources",
        "The news feeds: reliability, last fetch, last error or skip, event counts.",
        NoArgs,
        sources,
        NEWS,
        untrusted=True,
        row_cap=30,
        str_cap=160,
        drop=frozenset({"tags", "last_stats"}),
    ),
    _tool(
        "reports_index",
        "The stored reports this user may read (macro event, weekly review, a "
        "strategy's own, ...), newest first, with kinds and dates.",
        ReportsIndexArgs,
        reports_index,
        REPORTS,
        untrusted=True,  # a title is the report's first heading, which can quote a headline
        refs=_report_refs,
    ),
    _tool(
        "read_report",
        "Read one stored report for a stated question. Give the kind and date from "
        "reports_index and say what to look for; you get the findings, not the text.",
        ReadReportArgs,
        read_report,
        REPORTS,
        untrusted=True,
    ),
    _tool(
        "audit_chain",
        "Follow one row through the chain document, claim, event, prediction, signal, "
        "decision, order, fill, lot. Call this to explain where a trade or a call came from.",
        AuditChainArgs,
        audit_chain_tool,
        ANYONE,
        untrusted=True,
        refs=_chain_refs,
        max_chars=9000,
        row_cap=8,
        str_cap=260,
        drop=ROW_NOISE,
    ),
    _tool(
        "activity",
        "What happened in the last 24 hours, newest first: fills, decisions, calls "
        "registered and scored, job runs (admin).",
        ActivityArgs,
        activity_feed,
        ANYONE,
        untrusted=True,
        str_cap=200,
    ),
    _tool(
        "search",
        "Find things by name or text: instruments, strategies, themes, predictions, "
        "events, sources, reports. Call this first when the user names something you "
        "have no id for.",
        SearchArgs,
        search_tool,
        ANYONE,
        untrusted=True,
        refs=_search_refs,
    ),
    _tool(
        "market_sessions",
        "Which exchanges are open now, and the next open and close of each.",
        NoArgs,
        market_sessions,
        ANYONE,
    ),
    _tool(
        "ops_health",
        "Worker heartbeat and problems, runs in flight, today's LLM spend against the "
        "daily budget.",
        NoArgs,
        ops_health,
        ADMIN,
        untrusted=True,
    ),
    _tool(
        "llm_cost",
        "LLM spend over the last N days by agent, model or day.",
        CostArgs,
        llm_cost,
        ADMIN,
        row_cap=30,
    ),
    _tool(
        "review_queue",
        "What the weekly self-improvement review drafted for the owner: staged skill "
        "versions (what they change, the figures behind them, how they will be judged) "
        "and open parameter and allocation proposals with their backtest evidence. Read "
        "only: you can explain them, never activate or accept them.",
        ReviewQueueArgs,
        review_queue,
        ADMIN,
        untrusted=True,  # the reviewer's words and the drafted skill text are model-written
        refs=_review_refs,
        max_chars=9000,
        row_cap=10,
        str_cap=600,
    ),
]
