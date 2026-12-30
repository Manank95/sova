"""Sova command line: `uv run sova <command>`.

check-sources   probe every configured data/news source and report status
seed            load the domain seed pack (sources, instruments, entities, skills)
ingest          pull news from all (or one) configured source(s) into the graph
bars            fetch bars for a symbol through the fallback chain and store them
paper           paper portfolio: init | run <strategy> | fill | status | promote <strategy>
intraday        intraday bars <symbols> | run <strategy> | flatten | backtest <strategy>
backtest        deterministic 1d backtest with next-open execution and null baselines
strategy        owner intake: elicit <path> -> docs/strategies/<key>-spec.md | list-intake
decision        Jev decision-model shadow trial: probe "<text>" | shadow | compare --days N
worker          supervision: status (heartbeat, next jobs, last run per job) | health (exit 0/1)
forecast        model-only forecasts (persistence baseline): run|show|compare
api             serve the FastAPI app on SOVA_API_HOST:SOVA_API_PORT (127.0.0.1:8000) [--reload]
gateway         the whole app in this terminal: scheduler + API + built dashboard on one port
setup           first run (idempotent): tools, .env, db, schema, seed, check-llm, dashboard build
doctor          verify the install: OK/WARN/FAIL table with fix hints (exit 1 on FAIL) [--llm]
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sova.config import get_settings
from sova.db import session_scope
from sova.providers.base import SourceCheck


def _probe(source) -> SourceCheck:
    """Unconfigured sources may explain themselves (e.g. the Public.com stub);
    if their check() doesn't, fall back to a generic SKIP."""
    if source.is_configured():
        return source.check()
    try:
        chk = source.check()
        if not chk.configured and chk.detail:
            return chk
    except Exception:  # check() must never raise, but never trust that
        pass
    return SourceCheck(source.name, False, "no API key configured", configured=False)


def cmd_check_sources(args: argparse.Namespace) -> int:
    from sova.ingestion.registry import build_market_data, build_news_sources

    settings = get_settings()
    chain = build_market_data(settings)
    rows = []
    for source in [*chain._sources, chain._fallback]:
        rows.append(_probe(source))

    try:
        with session_scope() as session:
            for source in build_news_sources(settings, session):
                if args.news_filter and args.news_filter not in source.name:
                    continue
                rows.append(_probe(source))
    except Exception as exc:
        print(
            f"note: skipped DB-backed news sources ({type(exc).__name__}); "
            "start Postgres with `make db-up` to probe them\n"
        )

    width = max(len(r.name) for r in rows) if rows else 10
    failures = 0
    for r in rows:
        if not r.configured:
            status = "SKIP "
        elif r.ok:
            status = "OK   "
        else:
            status = "FAIL "
            failures += 1
        print(f"{status} {r.name:<{width}}  {r.detail}")
    print(
        f"\n{len(rows)} sources, {failures} failing, "
        f"{sum(1 for r in rows if not r.configured)} unconfigured (blank key)"
    )
    return 1 if failures and args.strict else 0


def cmd_check_llm(args: argparse.Namespace) -> int:
    """Prove the configured LLM provider works: one short chat + one embedding."""
    from sova.providers.llm import describe_llm, get_llm_provider

    settings = get_settings()
    print(f"provider={settings.llm_provider} region={settings.aws_region}")
    info = describe_llm(settings)
    print(f"chat   via {info['chat']}")
    print(f"embed  via {info['embed']}")
    if info["key_env"]:  # the variable NAME and whether it is set - never the value
        state = "present" if info["key_present"] else "MISSING (add it to the repo-root .env)"
        print(f"key    {info['key_env']} {state}")
    if info["backup"]:
        print(f"backup {info['backup']}")
    if info.get("state"):  # recorded by the worker or an earlier run; no network needed
        print(f"state  {info['state']} (cleared by the next successful call)")
    try:
        llm = get_llm_provider(settings)
        resp = llm.chat([{"role": "user", "content": "Reply with the single word: ready"}])
        preview = resp.text.strip()[:60]
        print(f"chat  OK   model={resp.model} tokens_in={resp.tokens_in} -> {preview!r}")
        if resp.raw.get("backup_for"):
            print(
                f"WARN  {resp.raw['backup_for']} did NOT answer ({resp.raw.get('backup_reason')}"
                f"); this reply came from the {resp.raw.get('provider')} backup and is billed "
                f"there as {resp.model}. Fix the cause and run check-llm again."
            )
            if resp.raw.get("backup_kind") in ("auth", "billing"):
                print(
                    "FAIL  Anthropic rejected the key or the account (not a passing outage): "
                    "every chat call is billed at Bedrock rates until ANTHROPIC_API_KEY / "
                    "billing is fixed."
                )
                return 1
        if resp.raw.get("fallback_from"):
            print(
                f"WARN  {resp.raw['fallback_from']} is not available for this account "
                f"(Bedrock account-level entitlement, not IAM); calls use the fallback "
                f"{resp.model} until it is. Fix: Bedrock console > Model access + the "
                "Anthropic first-time-use form, valid payment method, then AWS Support "
                "(the error text says 'contact AWS Sales')."
            )
        vec = llm.embed(["crude oil supply shock"])[0]
        print(f"embed OK   dim={len(vec)} (schema expects {settings.embedding_dim})")
        if len(vec) != settings.embedding_dim:
            print("FAIL  embedding dimension mismatch with DB vector columns")
            return 1
        return 0
    except Exception as exc:
        print(f"FAIL  {type(exc).__name__}: {exc}")
        print(
            "hint: Bedrock needs model access enabled for both the chat and Titan v2 embed "
            "model ids in your region, and valid AWS credentials (AWS_PROFILE or keys)."
        )
        if settings.llm_provider == "anthropic":
            print(
                "hint: anthropic needs ANTHROPIC_API_KEY in the repo-root .env (chat) AND the "
                "Bedrock Titan embed model above (embeddings); a 404 means the model id is "
                "wrong or not available to the key's organization."
            )
        return 1


def cmd_skills(args: argparse.Namespace) -> int:
    """List skills/versions or promote a version to active (owner action)."""
    from sqlalchemy import select

    from sova.models import Skill, SkillVersion

    with session_scope() as session:
        if args.action == "list":
            rows = session.execute(
                select(Skill.key, SkillVersion.version, SkillVersion.status)
                .join(SkillVersion, SkillVersion.skill_id == Skill.id)
                .order_by(Skill.key, SkillVersion.version)
            ).all()
            for key, version, status in rows:
                print(f"{status:<8} v{version:<3} {key}")
            return 0
        skill = session.execute(select(Skill).where(Skill.key == args.key)).scalar_one_or_none()
        if skill is None:
            print(f"unknown skill {args.key!r}")
            return 1
        versions = (
            session.execute(select(SkillVersion).where(SkillVersion.skill_id == skill.id))
            .scalars()
            .all()
        )
        target = next((v for v in versions if v.version == args.version), None)
        if target is None:
            print(f"no version {args.version} for {args.key}")
            return 1
        # P5 M5: the same path and checks as Review's Activate (a reviewer draft needs the
        # unevaluated acknowledgement and must pass the content policy; a rejected version
        # cannot be promoted), audited `skill.activated` with via=cli.
        from fastapi import HTTPException

        from sova.api.v1 import skill_review

        active = next((v for v in versions if v.status == "active"), None)
        try:
            result = skill_review.put_in_force(
                session,
                str(target.id),
                actor_id="owner",
                reason=getattr(args, "reason", "") or "sova skills promote",
                expected_active_id=str(active.id) if active else None,
                unevaluated_ack=bool(getattr(args, "unevaluated_ack", False)),
                via="cli",
            )
        except HTTPException as exc:
            print(f"refused: {exc.detail}")
            return 1
        target.evaluation = {**target.evaluation, "promoted_by": "owner", "via": "cli"}
        print(f"promoted {args.key} v{args.version} -> active ({result.detail})")
    return 0


def cmd_calendar(args: argparse.Namespace) -> int:
    """Session ribbon now, or the holiday list for a market/year (December review)."""
    from sova.knowledge import calendar

    if args.year:
        for market in args.market.split(",") if args.market else calendar.MARKETS:
            code = calendar.MARKETS[market].calendar_code
            cov = calendar.coverage_end(code)
            if cov is not None:
                print(f"note: {code} holiday data recorded through {cov} (precomputed calendar)")
            try:
                days = calendar.holidays(market, args.year)
            except ValueError as exc:
                print(f"{market} ({code}) {args.year}: NOT COVERED — {exc}")
                continue
            print(
                f"{market} ({calendar.MARKETS[market].calendar_code}) {args.year}: "
                f"{len(days)} weekday holidays"
            )
            for d in days:
                print(f"  {d.isoformat()} {d.strftime('%a')}")
        return 0
    for row in calendar.status_now():
        state = "OPEN " if row.get("open") else "closed"
        nxt = row.get("next_close") if row.get("open") else row.get("next_open")
        print(f"{state} {row['market']:<11} {row['label']:<40} next={nxt} {row.get('note') or ''}")
    return 0


def _llm_for(args: argparse.Namespace):
    from sova.providers.llm import get_llm_provider

    settings = get_settings()
    if getattr(args, "provider", None):
        settings = settings.model_copy(update={"llm_provider": args.provider})
    return get_llm_provider(settings)


def cmd_triage(args: argparse.Namespace) -> int:
    from sova.intelligence.triage import triage_pending

    with session_scope() as session:
        s = get_settings()  # same selection as the worker's triage step (lessons/0021)
        rep = triage_pending(
            session,
            _llm_for(args),
            limit=args.limit,
            window_h=s.triage_window_h,
            min_prescore=s.triage_min_prescore,
            swarm_min_relevance=s.swarm_min_relevance,
        )
    print(
        f"considered={rep.considered} triaged={rep.triaged} swarms_opened={rep.swarms_opened} "
        f"injections={rep.injections_flagged} tokens={rep.tokens_in}/{rep.tokens_out} "
        f"errors={len(rep.errors)}"
    )
    for e in rep.errors[:3]:
        print(f"  error: {e}")
    return 0


def cmd_embed(args: argparse.Namespace) -> int:
    from sova.intelligence.embeddings import process_new_events

    with session_scope() as session:
        rep = process_new_events(session, _llm_for(args), limit=args.limit)
    print(
        f"embedded={rep.embedded} duplicates_collapsed={rep.duplicates_collapsed} "
        f"historical_links={rep.historical_links} errors={rep.errors}"
    )
    return 0


def cmd_research(args: argparse.Namespace) -> int:
    from sova.intelligence.swarm import run_swarm

    try:
        with session_scope() as session:
            res = run_swarm(
                session, _llm_for(args), args.event_id, max_predictions=args.max_predictions
            )
    except Exception as exc:  # LLM/provider failures are reported, not tracebacked
        print(f"FAIL {type(exc).__name__}: {str(exc)[:300]}")
        return 1
    print(
        f"swarm run={res.parent_run_id} claims+={res.claims_added} edges+={res.edges_added} "
        f"candidates={res.candidate_predictions} registered={len(res.registered_prediction_ids)} "
        f"rejected={len(res.rejected)} tokens={res.tokens_in}/{res.tokens_out} "
        f"cache_read={res.cache_read_tokens} cache_write={res.cache_write_tokens}"
    )
    for pid in res.registered_prediction_ids:
        print(f"  prediction {pid}")
    for r in res.rejected[:5]:
        print(f"  rejected: {r}")
    for n in res.notes[:5]:
        print(f"  note: {n}")
    return 0


def cmd_swarm(args: argparse.Namespace) -> int:
    """Drain `event.triaged` bus messages: one research swarm per message (what the
    worker's swarm consumer does), so the owner can run it by hand and see results."""
    from sova.worker.jobs import consume_swarms

    with session_scope() as session:
        rep = consume_swarms(
            session,
            _llm_for(args),
            max_swarms=args.max,
            # same ordering, expiry and storyline guard as the worker
            max_age_h=get_settings().swarm_max_age_h,
            storyline_window_h=get_settings().swarm_storyline_window_h,
            storyline_distance=get_settings().swarm_storyline_distance,
        )
    print(f"swarms={len(rep['swarms'])} failed={rep['failed']}")
    for r in rep["swarms"]:
        if "error" in r:
            print(f"  event {r['event_id']}: FAIL {r['error']}")
        else:
            print(
                f"  event {r['event_id']}: registered={len(r['predictions'])} "
                f"rejected={r['rejected']}"
            )
            for pid in r["predictions"]:
                print(f"    prediction {pid}")
    return 0


def cmd_score(args: argparse.Namespace) -> int:
    from sova.ingestion.registry import build_market_data
    from sova.intelligence.scorer import calibration_table, score_matured

    with session_scope() as session:
        rep = score_matured(session, build_market_data(get_settings()))
        table = calibration_table(session, group_by=args.by, mode=args.mode)
    print(
        f"matured={rep.matured} scored={rep.scored} hits={rep.hits} "
        f"unscorable={rep.unscorable} pending={rep.pending} "
        f"mean_brier={rep.mean_brier}"
    )
    for row in table:
        print(
            f"  {row[args.by]!s:<28} n={row['n']:<4} hit={row['hit_rate']:.2f} "
            f"brier={row['mean_brier']:.3f} conf={row['mean_confidence']:.2f}"
        )
    return 0


def cmd_retrodict(args: argparse.Namespace) -> int:
    from sova.ingestion.registry import build_market_data
    from sova.intelligence.retrodiction import EpisodeSpec, run_retrodiction

    as_of = datetime.fromisoformat(args.as_of)
    if as_of.tzinfo is None:
        as_of = as_of.replace(tzinfo=UTC)
    spec = EpisodeSpec(
        as_of=as_of,
        window_hours=args.hours,
        max_events=args.max_events,
        label=args.label,
        min_importance=args.min_importance,
        horizon_cap_days=args.horizon_cap_days,
    )
    now = None
    if args.now:
        now = datetime.fromisoformat(args.now)
        now = now.replace(tzinfo=UTC) if now.tzinfo is None else now
    with session_scope() as session:
        if args.fixture:
            from sova.intelligence.retrodiction import load_episode_fixture

            load_episode_fixture(session, args.fixture)
        rep = run_retrodiction(
            session, _llm_for(args), spec, chain=build_market_data(get_settings()), now=now
        )
    print(
        f"episode={rep.label or as_of.isoformat()} events={rep.events_considered} "
        f"swarms={rep.swarms_run} "
        f"registered={rep.predictions_registered} scored={rep.predictions_scored} hits={rep.hits} "
        f"mean_brier={rep.mean_brier} tokens={rep.tokens_in}/{rep.tokens_out}"
    )
    for row in rep.per_prediction[:10]:
        print(f"  {row}")
    for n in rep.notes[:8]:
        print(f"  note: {n}")
    return 0


def cmd_seed(args: argparse.Namespace) -> int:
    from sova.knowledge.seed_loader import run_seed

    with session_scope() as session:
        report = run_seed(session, force_skills=bool(getattr(args, "force_skills", False)))
    print(
        f"sources={report.sources} instruments={report.instruments} entities={report.entities} "
        f"skills+={report.skills_created} versions+={report.skill_versions_created} "
        f"unchanged={report.skill_versions_unchanged}"
        + (f" held={report.skill_versions_held}" if report.skill_versions_held else "")
    )
    for note in report.notes:
        print(f"note: {note}")
    return 0


def cmd_ingest(args: argparse.Namespace) -> int:
    from sova.ingestion.news.service import ingest_source_safe
    from sova.ingestion.registry import build_news_sources

    settings = get_settings()
    since = datetime.now(UTC) - timedelta(hours=args.hours) if args.hours else None
    totals = {"fetched": 0, "new_documents": 0, "new_events": 0, "duplicates": 0}
    with session_scope() as session:
        for source in build_news_sources(settings, session):
            if args.source and args.source not in source.name:
                continue
            stats = ingest_source_safe(session, source, since=since, limit=args.limit)
            session.commit()  # per source, as the worker job does (lessons/0013)
            if stats.fetched == 0 and stats.errors:
                print(f"FAIL {source.name}: {stats.errors[0]}")
                continue
            print(
                f"ok   {source.name}: fetched={stats.fetched} new_docs={stats.new_documents} "
                f"new_events={stats.new_events} dup={stats.duplicates} errors={len(stats.errors)}"
            )
            for k in totals:
                totals[k] += getattr(stats, k)
    print(f"\ntotal: {totals}")
    return 0


def cmd_bars(args: argparse.Namespace) -> int:
    from sova.ingestion.marketdata.service import resolve_instrument, upsert_bars
    from sova.ingestion.registry import build_market_data

    settings = get_settings()
    chain = build_market_data(settings)
    end = datetime.now(UTC)
    start = end - timedelta(days=args.days)
    with session_scope() as session:
        inst = resolve_instrument(session, args.symbol, create=False)
        asset_class = inst.asset_class if inst else args.asset_class
        bars = chain.get_bars(args.symbol, args.timeframe, start, end, asset_class=asset_class)
        if inst is None:
            inst = resolve_instrument(session, args.symbol, asset_class=asset_class)
        written = upsert_bars(session, inst, args.timeframe, bars, chain.last_source or "unknown")
    print(f"{args.symbol}: {written} bars ({args.timeframe}) via {chain.last_source}")
    if bars:
        b = bars[-1]
        print(f"latest {b.ts.isoformat()} O={b.open} H={b.high} L={b.low} C={b.close} V={b.volume}")
    return 0


def cmd_broker(args: argparse.Namespace) -> int:
    """`sova broker check|account|positions [--broker sim|alpaca_paper]`: read-only
    probes of the paper broker; never places an order. Defaults to Alpaca paper when
    keys are configured, else the in-process simulator."""
    from sova.providers.base import LiveTradingLockedError
    from sova.providers.broker import build_broker, default_broker_name
    from sova.providers.broker.alpaca_paper import PAPER_HOST, AlpacaError

    settings = get_settings()
    name = args.broker or default_broker_name(settings)
    try:
        broker = build_broker(settings, name)
    except LiveTradingLockedError as exc:
        print(f"FAIL  {name}: {exc}")
        return 1
    where = PAPER_HOST if name == "alpaca_paper" else "in-process simulator"
    print(f"broker: {name} ({where}; mode={broker.mode})")
    try:
        if args.action == "check":
            chk = broker.check()
            status = "SKIP " if not chk.configured else ("OK   " if chk.ok else "FAIL ")
            print(f"{status} {chk.name}  {chk.detail}")
            return 0 if chk.ok or not chk.configured else 1
        if args.action == "account":
            for key, value in broker.get_account().items():
                print(f"{key:<13} {value}")
            return 0
        positions = broker.get_positions()
        if not positions:
            print("(no open positions)")
            return 0
        width = max(len(symbol) for symbol in positions)
        for symbol, qty in sorted(positions.items()):
            print(f"{symbol:<{width}}  {qty}")
        return 0
    except AlpacaError as exc:
        print(f"FAIL  {name}: {exc}")
        return 1


def _paper_broker(session, name: str, now, allow_closed: bool):
    """sim: strict market-hours broker priced from stored closes (allow_closed is an
    explicit owner choice for smoke runs); others via the brokers stream's build_broker."""
    from sova.execution.engine import sim_broker_from_bars

    if name == "sim":
        return sim_broker_from_bars(session, now, allow_closed=allow_closed)
    from sova.providers.broker import build_broker

    return build_broker(get_settings(), name)


def _llm_for_strategy(strategy_key: str | None):
    """The configured LLM provider, only for strategies that declare `uses_llm`
    (a brief before it trades); code-only strategies get None."""
    if not strategy_key:
        return None
    from sova.execution.registry import available

    cls = available().get(strategy_key)
    if cls is None or not getattr(cls, "uses_llm", False):
        return None
    from sova.providers.llm import get_llm_provider

    return get_llm_provider(get_settings())


def _paper_engine(session, portfolio, broker_name, now, allow_closed, intraday=False, llm=None):
    """ExecutionEngine for `paper run/fill`. In intraday mode the sim broker follows the
    engine clock (pinned per bar by `run_intraday`) and prices from the latest KNOWN
    5m/1d bar; otherwise the P3 daily-close broker."""
    from sova.execution.engine import ExecutionEngine, sim_broker_from_bars
    from sova.risk.engine import RiskEngine

    if broker_name == "sim" and intraday:
        holder: dict = {}
        broker = sim_broker_from_bars(
            session,
            allow_closed=allow_closed,
            now_fn=lambda: holder["engine"].now() if "engine" in holder else now,
            timeframes=("1d", "5m"),
        )
    else:
        broker = _paper_broker(session, broker_name, now, allow_closed)
        holder = {}
    engine = ExecutionEngine(
        session,
        broker,
        risk_engine=RiskEngine(session),
        portfolio=portfolio,
        defer_when_closed=(broker_name == "sim" and not allow_closed and not intraday),
        llm=llm,
        mark_timeframes=("1d", "5m") if intraday else ("1d",),
    )
    holder["engine"] = engine
    return engine


def _ensure_base_allocation(session, portfolio, strategy, target_pct, advisory=False):
    """Owner base target (design §5 layer 3) for a strategy that has none in force.
    Bootstrapped by `sova paper init` because the risk engine's `strategy_bucket`
    check fails closed without one; edit later via the allocation view / CLI."""
    from datetime import UTC, datetime
    from decimal import Decimal

    from sqlalchemy import select

    from sova.models import Allocation
    from sova.services import audit

    now = datetime.now(UTC)
    rows = (
        session.execute(
            select(Allocation).where(
                Allocation.portfolio_id == portfolio.id,
                Allocation.strategy_id == strategy.id,
                Allocation.effective_from <= now,
            )
        )
        .scalars()
        .all()
    )
    current = [r for r in rows if r.effective_to is None or r.effective_to > now]
    if current:
        return sorted(current, key=lambda r: r.effective_from)[-1]
    # An advisory strategy never trades: a share for it would be taken from the ones that do.
    target = Decimal(0 if advisory else str(target_pct))
    alloc = Allocation(
        portfolio_id=portfolio.id,
        strategy_id=strategy.id,
        target_pct=target,
        min_pct=Decimal("0"),
        max_pct=min(Decimal("100"), target * 2),
        set_by_kind="user",
        set_by_id="owner",
        rationale="default base target from `sova paper init`",
    )
    session.add(alloc)
    session.flush()
    audit.record(
        session,
        actor_kind="user",
        actor_id="owner",
        action="allocation.created",
        object_type="allocation",
        object_id=str(alloc.id),
        after={"strategy": strategy.key, "target_pct": str(target), "via": "paper init"},
    )
    return alloc


def _print_reconcile(recon) -> None:
    if recon.reconciled:
        print(
            f"reconciled in-flight orders: polled={recon.reconciled} filled={recon.filled} "
            f"partial={recon.partial} cancelled={recon.cancelled} new_fills={len(recon.fill_ids)}"
        )
    for n in recon.notes:
        print(f"  note: {n}")


def cmd_paper(args: argparse.Namespace) -> int:
    """Paper portfolio lifecycle: init | run <strategy> | fill | status | promote <strategy>.

    `run` and `fill` first reconcile orders the broker accepted asynchronously
    (Alpaca paper) — booking fills that landed since the last tick — then submit
    orders deferred while the market was closed, then (`run`) tick the strategy."""
    from sqlalchemy import select

    from sova.execution import portfolio as pf
    from sova.execution.registry import available, ensure_strategy_row
    from sova.models import Decision, Instrument, Order, Signal, Strategy
    from sova.services import audit

    now = datetime.now(UTC)
    with session_scope() as session:
        if args.action == "init":
            portfolio = pf.ensure_default_portfolio(
                session, initial_capital=args.capital, reserved_capital=args.reserve
            )
            print(
                f"portfolio {portfolio.name} id={portfolio.id} capital={portfolio.initial_capital} "
                f"reserve={portfolio.reserved_capital} mode={portfolio.mode}"
            )
            for key, cls in sorted(available().items()):
                row = ensure_strategy_row(session, cls)
                alloc = _ensure_base_allocation(
                    session,
                    portfolio,
                    row,
                    args.target_pct,
                    advisory=getattr(cls, "advisory", False)
                    and not (row.config or {}).get("auto_paper_trade"),
                )
                print(
                    f"strategy {key:<22} status={row.status:<9} family={row.family} "
                    f"target={alloc.target_pct}% [{alloc.min_pct}-{alloc.max_pct}] id={row.id}"
                )
            return 0

        portfolio = pf.ensure_default_portfolio(session)
        if args.action == "flatten":
            # Close every open paper position of one strategy through the normal engine
            # path (close decisions -> orders; the sim broker defers to the next open when
            # the market is closed, `paper.fill` executes them). Owner tool for retiring a
            # strategy that holds positions nobody manages (S3: the baselines).
            if not args.strategy_key:
                print("paper flatten needs a strategy key")
                return 2
            engine = _paper_engine(session, portfolio, args.broker, now, args.allow_closed)
            rep = engine.flatten(args.strategy_key, now=now, reason="owner flatten (sova paper)")
            print(
                f"{rep.strategy_key}: signals={rep.signals} approved={rep.approved} "
                f"rejected={rep.rejected} filled={rep.filled} pending={rep.pending} "
                f"unfilled={rep.unfilled}"
            )
            for did in rep.decision_ids:
                d = session.get(Decision, did)
                sym = session.get(Instrument, d.instrument_id).symbol
                print(f"  {d.status:<9} {d.action:<9} {sym:<8} qty={d.quantity}")
            for n in rep.notes:
                print(f"  note: {n}")
            return 0
        if args.action in ("run", "fill"):
            if args.action == "run" and not args.strategy_key:
                print("paper run needs a strategy key (see `sova paper init`)")
                return 2
            intraday_mode = bool(getattr(args, "intraday", False))
            engine = _paper_engine(
                session,
                portfolio,
                args.broker,
                now,
                args.allow_closed,
                intraday=intraday_mode,
                llm=_llm_for_strategy(args.strategy_key) if args.action == "run" else None,
            )
            broker = engine.broker
            _print_reconcile(engine.reconcile_submitted(now))
            max_age_days = float(get_settings().paper_order_max_age_days)
            if max_age_days > 0:  # as the worker's paper.fill does (B18)
                for note in engine.expire_stale_orders(timedelta(days=max_age_days)).notes:
                    print(f"expired order: {note}")
            pend = engine.fill_pending(
                args.strategy_key,
                next_open=get_settings().paper_deferred_fill == "next_open",
            )
            if pend.order_ids or pend.pending:
                print(
                    f"deferred orders: submitted={len(pend.order_ids)} filled={pend.filled} "
                    f"partial={pend.partial} unfilled={pend.unfilled} "
                    f"still_pending={pend.pending}"
                )
            if args.action == "fill":
                print(f"broker={broker.name} equity={pend.equity} cash={pend.cash}")
                return 0
            rep = (
                engine.run_intraday(args.strategy_key)
                if intraday_mode
                else engine.run_schedule(args.strategy_key)
            )
            print(
                f"{rep.strategy_key}: signals={rep.signals} approved={rep.approved} "
                f"rejected={rep.rejected} filled={rep.filled} pending={rep.pending} "
                f"unfilled={rep.unfilled} holds={rep.holds} noops={rep.noops}"
            )
            print(
                f"bucket={rep.bucket} ({rep.bucket_source}) equity={rep.equity} cash={rep.cash} "
                f"broker={broker.name}"
            )
            for did in rep.decision_ids:
                d = session.get(Decision, did)
                sym = session.get(Instrument, d.instrument_id).symbol
                failed = [c["check"] for c in d.risk_checks if not c["passed"]]
                print(
                    f"  {d.status:<9} {d.action:<9} {sym:<8} qty={d.quantity} notional={d.notional}"
                    + (f" failed={failed}" if failed else "")
                )
            for n in rep.notes:
                print(f"  note: {n}")
            return 0

        if args.action == "promote":
            from sova.execution.backtest import latest_backtest, promotion_blockers

            row = session.execute(
                select(Strategy).where(Strategy.key == args.strategy_key)
            ).scalar_one_or_none()
            if row is None:
                print(f"unknown strategy {args.strategy_key!r}; run `sova paper init` first")
                return 1
            # The gate judges the LATEST backtests row (any status): it must be
            # 'succeeded' with metrics and trades. Only promotion to paper is gated;
            # pausing / retiring / demoting needs no evidence.
            latest = latest_backtest(session, row.id)
            blockers = promotion_blockers(latest) if args.to == "paper" else []
            if latest is not None:
                m = latest.metrics or {}
                print(
                    f"latest backtest {latest.id} status={latest.status} "
                    f"period={latest.period_start:%Y-%m-%d}..{latest.period_end:%Y-%m-%d} "
                    f"sessions={m.get('sessions')} trades={m.get('trades')} "
                    f"total_return_pct={m.get('total_return_pct')} sharpe={m.get('sharpe')} "
                    f"max_drawdown_pct={m.get('max_drawdown_pct')} hit_rate={m.get('hit_rate')}"
                )
            if blockers and not getattr(args, "force", False):
                print(
                    f"{row.key}: promotion to paper refused: {'; '.join(blockers)}. Re-run "
                    f"`sova backtest {row.key} --start ... --end ...` until the latest row is "
                    "'succeeded' with trades, or pass --force (audited as strategy.promote_forced)."
                )
                return 1
            before = row.status
            row.status = args.to
            bt_id = str(latest.id) if latest is not None else None
            if blockers:
                audit.record(
                    session,
                    actor_kind="user",
                    actor_id="owner",
                    action="strategy.promote_forced",
                    object_type="strategy",
                    object_id=str(row.id),
                    before={"status": before},
                    after={"status": args.to, "backtest_id": bt_id, "blockers": blockers},
                    context={"via": "cli"},
                )
                print(f"{row.key}: gate overridden with --force ({'; '.join(blockers)})")
            audit.record(
                session,
                actor_kind="user",
                actor_id="owner",
                action="strategy.status_changed",
                object_type="strategy",
                object_id=str(row.id),
                before={"status": before},
                after={
                    "status": args.to,
                    "backtest_id": bt_id,
                    "backtest_status": latest.status if latest is not None else None,
                    "forced": bool(blockers),
                },
                context={"via": "cli"},
            )
            print(f"{row.key}: {before} -> {args.to}")
            return 0

        # status
        val = pf.valuation(session, portfolio, now)
        print(
            f"portfolio {portfolio.name} equity={val.equity} cash={val.cash} "
            f"reserve={portfolio.reserved_capital} gross_exposure={val.exposure['gross']} "
            f"({val.exposure['gross_pct_of_equity']}% of equity)"
        )
        if val.unpriced:
            print(f"  unpriced (carried at cost): {', '.join(val.unpriced)}")
        print("positions:")
        for m in val.marks:
            print(
                f"  {m['strategy_key'] or 'manual':<20} {m['symbol']:<8} qty={m['quantity']} "
                f"avg={m['avg_cost']} mark={m['mark']} notional={m['notional']} "
                f"upl={m['unrealized_pnl']}"
            )
        if not val.marks:
            print("  (none)")
        pending = session.execute(
            select(Order, Instrument)
            .join(Instrument, Instrument.id == Order.instrument_id)
            .where(Order.portfolio_id == portfolio.id, Order.status == "new")
            .order_by(Order.placed_at)
        ).all()
        if pending:
            print("pending orders (submit at next open):")
            for o, inst in pending:
                print(
                    f"  {o.side:<4} {inst.symbol:<8} qty={o.quantity} broker={o.broker} "
                    f"placed={o.placed_at:%Y-%m-%d %H:%M}"
                )
        in_flight = session.execute(
            select(Order, Instrument)
            .join(Instrument, Instrument.id == Order.instrument_id)
            .where(
                Order.portfolio_id == portfolio.id,
                Order.status.in_(("submitted", "partially_filled")),
            )
            .order_by(Order.placed_at)
        ).all()
        if in_flight:
            print("in-flight orders (accepted by the broker; reconciled on the next fill/run):")
            for o, inst in in_flight:
                print(
                    f"  {o.side:<4} {inst.symbol:<8} qty={o.quantity} status={o.status} "
                    f"broker={o.broker} id={o.broker_order_id} "
                    f"placed={o.placed_at:%Y-%m-%d %H:%M}"
                )
        rows = session.execute(
            select(Decision, Instrument, Strategy)
            .join(Instrument, Instrument.id == Decision.instrument_id)
            .outerjoin(Signal, Signal.id == Decision.signal_id)
            .outerjoin(Strategy, Strategy.id == Signal.strategy_id)
            .where(Decision.portfolio_id == portfolio.id)
            .order_by(Decision.created_at.desc())
            .limit(args.last)
        ).all()
        print(f"last {len(rows)} decisions:")
        for d, inst, strat in rows:
            failed = [c["check"] for c in d.risk_checks if not c["passed"]]
            print(
                f"  {d.created_at:%Y-%m-%d %H:%M} {d.status:<9} {d.action:<9} {inst.symbol:<8} "
                f"qty={d.quantity} notional={d.notional} strategy={strat.key if strat else '-'}"
                + (f" failed={failed}" if failed else "")
            )
    return 0


def cmd_backtest(args: argparse.Namespace) -> int:
    from datetime import date

    from sova.execution.backtest import run_backtest
    from sova.ingestion.registry import build_market_data

    universe = [s.strip() for s in args.universe.split(",") if s.strip()] if args.universe else None
    chain = None if args.no_backfill else build_market_data(get_settings())
    with session_scope() as session:
        res = run_backtest(
            session,
            args.strategy_key,
            date.fromisoformat(args.start),
            date.fromisoformat(args.end),
            universe=universe,
            chain=chain,
            persist=args.persist,
            initial_capital=args.capital,
            slippage_bps=args.slippage_bps,
        )
    m = res.metrics
    print(
        f"backtest {res.backtest_id} {res.strategy_key} {res.start}..{res.end} "
        f"universe={','.join(res.universe)} sessions={m['sessions']} status={res.status} "
        f"{'(portfolio persisted)' if res.persisted else '(throwaway portfolio)'}"
    )
    if res.status != "succeeded":
        print(
            f"  NOT promotion evidence: {'; '.join(m.get('gate_reasons') or [])} "
            f"(min sessions {m.get('gate_min_sessions')})"
        )
    base = m.get("baselines", {})
    bh, rnd = base.get("buy_hold", {}), base.get("random", {})
    print(f"{'metric':<22}{'strategy':>14}{'buy&hold':>14}{'random':>14}")
    for label, key in (
        ("total_return_pct", "total_return_pct"),
        ("cagr_pct", "cagr_pct"),
        ("sharpe", "sharpe"),
        ("volatility_pct", "volatility_pct"),
        ("max_drawdown_pct", "max_drawdown_pct"),
    ):
        print(
            f"{label:<22}{m.get(key, 0):>14.3f}{bh.get(key, float('nan')):>14.3f}"
            f"{rnd.get(key, float('nan')):>14.3f}"
        )
    print(
        f"trades={m['trades']} fees={m['fees']} hit_rate={m['hit_rate']} "
        f"closed_lots={m['closed_lots']} "
        f"signals={m['signals']} approved={m['approved']} rejected={m['rejected']} "
        f"final_equity={m['final_equity']}"
    )
    print(
        f"sharpe_vs_buy_hold={m.get('sharpe_vs_buy_hold')} "
        f"sharpe_vs_random={m.get('sharpe_vs_random')} "
        f"excess_return_vs_buy_hold_pct={m.get('excess_return_vs_buy_hold_pct')}"
    )
    for n in res.notes:
        print(f"  note: {n}")
    return 0


def set_owner_allocation(
    session,
    portfolio,
    strategy,
    target_pct: float,
    actor_id: str = "owner",
    via: str = "allocate set",
    reason: str | None = None,
    keep_bounds: bool = False,
):
    """Owner base target for one strategy: closes the owner/system rows in force and writes
    a new `set_by_kind='user'` row (audited `allocation.changed`). The owner's command only
    - no job or agent calls this (design §5: agents never change allocations).

    The defaults are the CLI's behaviour. The dashboard (`/api/v1`, admin only) passes the
    admin's user id as `actor_id`, `via="api"`, the typed `reason`, and `keep_bounds=True`
    so the stored min / max stay as they are instead of being reset to 0..2x target (there
    they are changed only through the guarded bounds endpoint). One audit row either way."""
    from decimal import Decimal

    from sqlalchemy import select

    from sova.models import Allocation
    from sova.services import audit

    if not 0 <= float(target_pct) <= 100:
        raise ValueError("target must be between 0 and 100 %")
    now = datetime.now(UTC)
    target = Decimal(str(target_pct))
    rows = (
        session.execute(
            select(Allocation).where(
                Allocation.portfolio_id == portfolio.id,
                Allocation.strategy_id == strategy.id,
                Allocation.effective_from <= now,
            )
        )
        .scalars()
        .all()
    )
    current = [r for r in rows if r.effective_to is None or r.effective_to > now]
    ordered = sorted(current, key=lambda r: r.effective_from)
    before = str(ordered[-1].target_pct) if ordered else None
    # the owner's own limits and reserve flag travel with the strategy, not with one row
    owner_rows = [r for r in ordered if r.set_by_kind != "system"]
    keep = owner_rows[-1] if owner_rows else (ordered[-1] if ordered else None)
    for r in current:
        r.effective_to = now
    alloc = Allocation(
        portfolio_id=portfolio.id,
        strategy_id=strategy.id,
        target_pct=target,
        min_pct=Decimal("0"),
        max_pct=min(Decimal("100"), target * 2),
        loss_limit_pct=keep.loss_limit_pct if keep else None,
        profit_limit_pct=keep.profit_limit_pct if keep else None,
        is_user_reserved=bool(keep.is_user_reserved) if keep else False,
        set_by_kind="user",
        set_by_id=actor_id,
        effective_from=now,
        rationale="owner base target via `sova allocate set`"
        if via == "allocate set"
        else f"owner base target via {via}",
    )
    if keep_bounds and keep is not None and keep.min_pct is not None and keep.max_pct is not None:
        alloc.min_pct, alloc.max_pct = keep.min_pct, keep.max_pct
    session.add(alloc)
    session.flush()
    audit.record(
        session,
        actor_kind="user",
        actor_id=actor_id,
        action="allocation.changed",
        object_type="allocation",
        object_id=str(alloc.id),
        before={"target_pct": before},
        after={"strategy": strategy.key, "target_pct": str(target), "via": via},
        context={"via": via, "reason": reason} if reason is not None else None,
    )
    return before, alloc


def set_owner_reserve(session, portfolio, amount: Decimal | None) -> Decimal:
    """The owner's reserve: cash no strategy may use. Audited; returns the old amount."""
    from sova.risk.allocation import Allocator
    from sova.services import audit

    equity, note = Allocator(session).equity(portfolio)
    if amount is None or amount < 0:
        raise ValueError("usage: sova allocate reserve --amount N (0 or more)")
    if equity is None or amount > equity:
        raise ValueError(f"the reserve cannot be more than the book is worth ({equity or note})")
    before = Decimal(portfolio.reserved_capital)
    portfolio.reserved_capital = amount
    audit.record(
        session,
        actor_kind="user",
        actor_id="owner",
        action="portfolio.reserve_changed",
        object_type="portfolio",
        object_id=str(portfolio.id),
        before={"reserved_capital": str(before)},
        after={"reserved_capital": str(amount)},
    )
    return before


def cmd_allocate(args: argparse.Namespace) -> int:
    """`sova allocate show|review|set|reserve [--portfolio NAME]`: deterministic allocator
    (design §5/§9). `show` prints base/tilt/effective targets per strategy; `review`
    proposes system-set allocation rows (dry run unless --apply)."""
    from sqlalchemy import select

    from sova.execution.manual import NAME as MANUAL
    from sova.models import Portfolio
    from sova.risk.allocation import Allocator

    now = datetime.now(UTC)
    with session_scope() as session:
        stmt = select(Portfolio).where(Portfolio.is_active.is_(True), Portfolio.name != MANUAL)
        if args.portfolio:
            stmt = stmt.where(Portfolio.name == args.portfolio)
        portfolio = session.execute(
            stmt.order_by(Portfolio.created_at.asc()).limit(1)
        ).scalar_one_or_none()
        if portfolio is None:
            print(
                f"no active portfolio named {args.portfolio!r}"
                if args.portfolio
                else "no active portfolio; run `sova paper init` first"
            )
            return 1
        if args.action == "reserve":
            try:
                before = set_owner_reserve(session, portfolio, args.amount)
            except ValueError as exc:
                print(f"error: {exc}")
                return 2
            print(f"{portfolio.name}: reserve {before} -> {portfolio.reserved_capital}")
            return 0
        if args.action == "set":
            from sqlalchemy import func

            from sova.models import Allocation, Strategy

            row = session.execute(
                select(Strategy).where(Strategy.key == args.strategy)
            ).scalar_one_or_none()
            if row is None or args.target_pct is None:
                print("usage: sova allocate set <strategy> --target-pct N (unknown strategy?)")
                return 2
            try:
                before, alloc = set_owner_allocation(session, portfolio, row, args.target_pct)
            except ValueError as exc:
                print(f"error: {exc}")
                return 2
            print(f"{row.key}: owner base target {before or 'none'}% -> {alloc.target_pct}%")
            session.flush()
            allocator = Allocator(session)
            budget = allocator.budget_pct(portfolio, datetime.now(UTC))
            deployed = session.execute(
                select(func.coalesce(func.sum(Allocation.target_pct), 0))
                .join(Strategy, Strategy.id == Allocation.strategy_id)
                .where(
                    Allocation.portfolio_id == portfolio.id,
                    Allocation.effective_to.is_(None),
                    Allocation.set_by_kind != "system",
                    Strategy.status.in_(("paper", "live")),
                )
            ).scalar_one()
            if float(deployed) > float(budget) + 0.5:
                print(
                    f"WARN: owner targets of trading strategies sum to {float(deployed):.1f}% but "
                    f"only {float(budget):.1f}% is outside the reserve; every bucket is scaled "
                    "down pro rata. Lower another strategy to keep the numbers you set."
                )
            return 0
        alloc = Allocator(session)
        equity, equity_note = alloc.equity(portfolio)
        budget = alloc.budget_pct(portfolio, now)
        print(
            f"portfolio {portfolio.name} ({portfolio.base_currency}) capital="
            f"{portfolio.initial_capital} reserve={portfolio.reserved_capital} "
            f"({alloc.reserve_pct(portfolio):.2f}%) equity="
            f"{f'{equity:.2f}' if equity is not None else 'unknown: ' + equity_note} "
            f"budget={budget:.3f}%"
        )
        rows = alloc.target_report(portfolio, now)
        if not rows:
            print("no allocation rows in force; set owner base targets first")
            return 0
        width = max(len(r.strategy_key) for r in rows)
        print(
            f"{'strategy':<{width}}  {'status':<9} {'base':>7} {'bounds':>13} {'tilt':>6} "
            f"{'effective':>9} {'deployed':>9} {'bucket':>12} {'exposure':>12}"
        )
        for r in rows:
            lo = "-" if r.min_pct is None else r.min_pct
            hi = "-" if r.max_pct is None else r.max_pct
            bounds = f"{lo}..{hi}"
            bucket = alloc.bucket(portfolio, r.strategy_id, now).notional
            exposure = alloc.strategy_exposure(portfolio, r.strategy_id)
            exp_s = f"{exposure:.2f}" if exposure is not None else "unknown"
            print(
                f"{r.strategy_key:<{width}}  {r.status:<9} {r.base_pct:>7} {bounds:>13} "
                f"{r.tilt_pts:>+6} {r.effective_pct:>9} {r.deployable_pct:>9} "
                f"{bucket:>12.2f} {exp_s:>12}"
            )
            print(f"{'':<{width}}  {'virtual: ' if r.virtual else ''}{r.rationale}")
        if args.action == "show":
            return 0
        rep = alloc.propose_rebalance(portfolio, now, dry_run=not args.apply)
        mode = "APPLIED" if args.apply else "dry run"
        print(
            f"\nreview ({mode}): {len(rep.proposals)} change(s), {len(rep.unchanged)} unchanged, "
            f"{len(rep.rejected)} rejected"
        )
        keys = {r.strategy_id: r.strategy_key for r in rows}
        for row in rep.proposals:
            key = keys.get(row.strategy_id, row.strategy_id)
            print(f"  {key}: -> {row.target_pct}%  {row.rationale}")
        for rej in rep.rejected:
            print(f"  REJECTED {keys.get(rej['strategy_id'], rej['strategy_id'])}: {rej['reason']}")
        for note in rep.notes:
            print(f"  note: {note}")
        if not args.apply and rep.proposals:
            print("re-run with --apply to write these allocation rows (set_by_kind=system)")
    return 0


def cmd_strategy(args: argparse.Namespace) -> int:
    """`sova strategy elicit <path> [--key K] [--out DIR] [--provider P]` turns owner prose
    into docs/strategies/<key>-spec.md (+ .json) and prints the ambiguity list; `sova
    strategy list-intake` shows every intake file and whether a spec exists for it."""
    from sova.intelligence.elicit import list_intake, run_elicitation

    if args.action == "list-intake":
        entries = list_intake()
        if not entries:
            print("no intake files in docs/strategies/intake/ or private/intake/")
            return 0
        print(f"{'file':<40}{'key':<32}spec")
        for e in entries:
            spec = str(e.spec_path.relative_to(e.spec_path.parents[2])) if e.has_spec else "no"
            print(f"{e.path.name:<40}{e.key:<32}{spec}")
        return 0

    if not args.path:
        print("usage: sova strategy elicit <path> [--key K] [--out DIR] [--provider P]")
        return 2
    llm = _llm_for(args)
    with session_scope() as session:
        rep = run_elicitation(
            session, llm, args.path, key=args.key or None, out_dir=args.out or None
        )
        es, s = rep.elicited, rep.elicited.spec
        row_state = (
            f"created key={rep.strategy.key} status={rep.strategy.status}"
            if rep.created_row
            else f"exists key={rep.strategy.key} status={rep.strategy.status} (left unchanged)"
        )
    wd_entry = sum(r.well_defined for r in s.entry_rules)
    wd_exit = sum(r.well_defined for r in s.exit_rules)
    print(
        f"elicited {es.key} from {es.source_name} (model={es.model} chunks={es.chunks} "
        f"confidence={s.confidence_in_spec:.2f}{' OFFLINE STUB' if es.stub else ''})"
    )
    print(
        f"family={s.family} markets={','.join(s.markets) or '-'} "
        f"entry_rules={len(s.entry_rules)} (well-defined {wd_entry}) "
        f"exit_rules={len(s.exit_rules)} (well-defined {wd_exit}) "
        f"filters={len(s.filters)} llm_steps={len(s.llm_steps)} risks={len(s.risks)} "
        f"tokens={es.usage.get('input', 0)}/{es.usage.get('output', 0)}"
    )
    if s.injection_suspected:
        print("WARNING: injection suspected in the source text; instructions were ignored")
    if es.missing_skills:
        print(f"note: skills missing (run `sova seed`): {', '.join(es.missing_skills)}")
    print(f"Ambiguities ({len(s.ambiguities)}) - answer these in the spec or in chat:")
    for i, a in enumerate(s.ambiguities, 1):
        print(f"  {i}. {a.question}")
        print(f"     default: {a.assumed_default}")
        print(f"     why: {a.why_it_matters}")
    print(f"spec: {rep.md_path}")
    print(f"json: {rep.json_path}")
    print(f"strategies row: {row_state}")
    return 0


def cmd_intraday(args: argparse.Namespace) -> int:
    """`sova intraday bars <symbols> [--timeframe 5m] [--sessions N]` fetches and stores
    intraday bars through the market-data chain (Alpaca IEX first; read-only data).
    `sova intraday run <key> [--now ISO] [--dry-run] [--no-risk]` replays the stored
    bars of the current session through the engine (`run_intraday`) with the sim
    broker; `--dry-run` rolls everything back. `sova intraday flatten [<key>]` applies
    the flat_by / leveraged holding-limit rules. `sova intraday backtest <key>
    --start --end` replays stored 5m bars day by day (proxy decision, no LLM)."""
    from sova.execution import portfolio as pf
    from sova.execution.engine import ExecutionEngine, sim_broker_from_bars
    from sova.models import Decision, Instrument
    from sova.risk.engine import RiskEngine

    now = datetime.fromisoformat(args.now).astimezone(UTC) if args.now else datetime.now(UTC)
    if args.action == "bars":
        from sova.ingestion.marketdata.intraday_service import fetch_intraday_bars
        from sova.ingestion.registry import build_market_data

        symbols = [s.strip() for s in (args.target or "").split(",") if s.strip()]
        if not symbols:
            print("intraday bars needs a comma-separated symbol list")
            return 2
        chain = build_market_data(get_settings())
        with session_scope() as session:
            rep = fetch_intraday_bars(
                session, chain, symbols, args.timeframe, now=now, sessions=args.sessions
            )
        print(
            f"{args.timeframe} bars {rep.start.isoformat(timespec='minutes')} -> "
            f"{rep.end.isoformat(timespec='minutes')}"
        )
        for sym in symbols:
            sym = sym.upper()
            if sym in rep.errors:
                print(f"  {sym:<8} ERROR {rep.errors[sym]}")
            elif sym in rep.skipped:
                print(f"  {sym:<8} skipped: no instrument row (seed it first)")
            else:
                print(
                    f"  {sym:<8} {rep.written.get(sym, 0):>4} bars via {rep.sources.get(sym)} "
                    f"latest {rep.latest.get(sym, '-')}"
                )
        return 1 if rep.errors and not rep.written else 0

    if args.action == "backtest":
        from datetime import date

        from sova.execution.backtest import run_intraday_backtest
        from sova.ingestion.registry import build_market_data

        chain = None if args.no_backfill else build_market_data(get_settings())
        with session_scope() as session:
            res = run_intraday_backtest(
                session,
                args.target,
                date.fromisoformat(args.start),
                date.fromisoformat(args.end),
                timeframe=args.timeframe,
                chain=chain,
                persist=args.persist,
                initial_capital=args.capital,
                slippage_bps=args.slippage_bps,
            )
        m = res.metrics
        print(
            f"intraday backtest {res.backtest_id} {res.strategy_key} {res.start}..{res.end} "
            f"{args.timeframe} status={res.status} sessions={m['sessions']} trades={m['trades']} "
            f"total_return={m['total_return_pct']}% sharpe={m['sharpe']} "
            f"max_dd={m['max_drawdown_pct']}% hit_rate={m['hit_rate']} "
            f"signals={m['signals']} approved={m['approved']} rejected={m['rejected']}"
        )
        if res.status != "succeeded":
            print(
                f"  NOT promotion evidence: {'; '.join(m.get('gate_reasons') or [])} "
                f"(min sessions {m.get('gate_min_sessions')})"
            )
        bh = m.get("baselines", {}).get("buy_hold")
        if bh:
            print(f"buy&hold {bh['symbol']}: {bh['total_return_pct']}% sharpe={bh['sharpe']}")
        for n in res.notes:
            print(f"  note: {n}")
        return 0

    # run | flatten
    with session_scope() as session:
        portfolio = pf.ensure_default_portfolio(session)
        holder: dict = {}
        broker = sim_broker_from_bars(
            session,
            allow_closed=args.allow_closed,
            now_fn=lambda: holder["engine"].now() if "engine" in holder else now,
            timeframes=("1d", args.timeframe),
        )
        engine = ExecutionEngine(
            session,
            broker,
            risk_engine=None if args.no_risk else RiskEngine(session),
            portfolio=portfolio,
            now_fn=lambda: now,
            mark_timeframes=("1d", args.timeframe),
        )
        holder["engine"] = engine
        sp = session.begin_nested()
        try:
            if args.action == "run":
                if not args.target:
                    print("intraday run needs a strategy key")
                    return 2
                rep = engine.run_intraday(args.target, now=now, timeframe=args.timeframe)
            else:
                rep = engine.enforce_holding_limits(now=now)
                if args.target:
                    from sova.execution.registry import ensure_strategy_row, load_strategy

                    row = ensure_strategy_row(session, type(load_strategy(args.target)))
                    engine._merge(rep, engine.flatten(row, now=now, reason="cli flatten"))
            print(
                f"{rep.strategy_key}: signals={rep.signals} approved={rep.approved} "
                f"rejected={rep.rejected} filled={rep.filled} unfilled={rep.unfilled} "
                f"holds={rep.holds} noops={rep.noops} as_of={now.isoformat(timespec='minutes')}"
                + (" [DRY RUN: rolled back]" if args.dry_run else "")
            )
            for did in rep.decision_ids:
                d = session.get(Decision, did)
                sym = session.get(Instrument, d.instrument_id).symbol
                failed = [c["check"] for c in d.risk_checks if not c["passed"]]
                print(
                    f"  {d.status:<9} {d.action:<9} {sym:<8} qty={d.quantity} "
                    f"notional={d.notional} at={d.resolved_at:%H:%M}"
                    + (f" failed={failed}" if failed else "")
                )
            for n in rep.notes:
                print(f"  note: {n}")
            if args.action == "run":
                val = pf.valuation(session, portfolio, now, price_fn=engine.mark)
                print(f"equity={val.equity} cash={val.cash} positions={len(val.marks)}")
        finally:
            if args.dry_run:
                sp.rollback()
            else:
                sp.commit()
    return 0


def cmd_cost(args: argparse.Namespace) -> int:
    """LLM spend from agent_runs at list prices: today | month, by agent | model | day,
    plus where today stands against the daily budget guard (docs/operations.md)."""
    from sova.intelligence.cost import day_start, month_start, spend

    settings = get_settings()
    now = datetime.now(UTC)
    since = day_start(now) if args.period == "today" else month_start(now)
    with session_scope() as session:
        rep = spend(session, since, now, by=args.by, settings=settings)
        today = rep if args.period == "today" else spend(session, day_start(now), now)
    print(
        f"LLM spend {args.period} (since {since:%Y-%m-%d %H:%M} UTC) by {args.by} — "
        "list prices, verify against your Bedrock bill"
    )
    width = max([len(r.key) for r in rep.rows] + [len(args.by)])
    print(
        f"{args.by:<{width}}  {'runs':>5}  {'input':>10}  {'output':>9}  "
        f"{'cache_rd':>10}  {'cache_wr':>9}  {'usd':>9}"
    )
    for r in rep.rows:
        print(
            f"{r.key:<{width}}  {r.runs:>5}  {r.input:>10,}  {r.output:>9,}  "
            f"{r.cache_read:>10,}  {r.cache_write:>9,}  {r.cost_usd:>9.4f}"
        )
    print(f"total: ${rep.total_usd:.4f} over {rep.runs} priced run(s)")
    budget = settings.llm_daily_budget_usd
    if budget > 0:
        pct = 100.0 * today.total_usd / budget
        print(
            f"budget: ${budget:.2f}/day, today ${today.total_usd:.4f} ({pct:.0f}%), "
            f"hard stop {'on' if settings.llm_budget_hard_stop else 'off'}"
        )
    else:
        print(f"budget: disabled (SOVA_LLM_DAILY_BUDGET_USD=0); today ${today.total_usd:.4f}")
    if rep.unknown_models:
        print(
            "note: priced at the default rate (not in cost.PRICE_TABLE): "
            + ", ".join(rep.unknown_models)
        )
    return 0


def _decision_providers(args: argparse.Namespace, both: bool) -> list:
    """Jev first when SOVA_TYPESAFE_API_KEY is set; the LLM adapter when `both` or as the
    only option without a key. Tests monkeypatch this to stay off the network."""
    from sova.providers.decision import JevDecisionProvider, LLMDecisionProvider

    settings = get_settings()
    out: list = []
    if settings.typesafe_api_key:
        out.append(JevDecisionProvider(settings.typesafe_api_key, model=settings.typesafe_model))
    else:
        print("jev: SOVA_TYPESAFE_API_KEY not set (repo-root .env); LLM adapter only")
    if both or not out:
        out.append(LLMDecisionProvider(_llm_for(args)))
    return out


def _print_decision(res) -> None:
    usage = res.usage
    print(
        f"== {res.provider} ({res.model}; {res.latency_ms} ms; "
        f"{usage.get('input', 0)} in / {usage.get('output', 0)} out tokens)"
    )
    for name, ans in res.answers.items():
        top = sorted(ans.probabilities.items(), key=lambda kv: -kv[1])[:4]
        dist = " ".join(f"{k}:{v:.2f}" for k, v in top)
        if ans.type == "score":
            print(
                f"  {name:<20} score {float(ans.value):.2f}/{ans.top_level} -> {ans.unit:.2f}  "
                f"conf {ans.confidence:.2f}  p[{dist}]"
            )
        elif ans.type == "choice":
            print(f"  {name:<20} {ans.value}  conf {ans.confidence:.2f}  p[{dist}]")
        else:
            print(f"  {name:<20} {float(ans.value):.2f}")


def _fmt(v, width: int) -> str:
    return f"{(f'{float(v):.2f}' if v is not None else '-'):>{width}}"


def cmd_decision(args: argparse.Namespace) -> int:
    """Jev (TypeSafe) decision-model shadow trial: probe one text through Jev and the LLM
    adapter, shadow-score triaged events now, or print the agreement / Brier comparison.
    Nothing here changes triage's verdict (docs/research/jev-typesafe-2026-10.md)."""
    import json
    import uuid as _uuid

    from sova.intelligence.decision_shadow import (
        compare_shadow,
        event_state,
        pending_shadow_events,
        shadow_score,
        triage_questions,
    )
    from sova.models import Event
    from sova.providers.decision import DecisionUnavailable

    if args.action == "probe":
        if not args.text and not args.event:
            print("probe needs a text argument or --event <uuid>")
            return 2
        state = args.text or ""
        triage_line = None
        if args.event:
            with session_scope() as session:
                ev = session.get(Event, _uuid.UUID(args.event))
                if ev is None:
                    print(f"no event {args.event}")
                    return 1
                state = event_state(session, ev)
                tri = ev.attrs.get("triage") or {}
                triage_line = (
                    f"triage verdict: importance={tri.get('importance')} type={ev.event_type} "
                    f"injection={bool(ev.attrs.get('injection_flag'))} "
                    f"why={str(tri.get('why', ''))[:120]}"
                )
        print(f"state ({len(state)} chars, public text only):\n{state}\n")
        if triage_line:
            print(triage_line + "\n")
        questions = triage_questions()
        rc = 0
        for provider in _decision_providers(args, both=True):
            try:
                res = provider.decide(state, questions)
            except DecisionUnavailable as exc:
                print(f"== {provider.name}: unavailable: {exc}")
                rc = 1
                continue
            if args.json:
                print(json.dumps(res.as_dict(), indent=1, sort_keys=True))
            else:
                _print_decision(res)
        return rc

    if args.action == "shadow":
        provider = _decision_providers(args, both=False)[0]
        if provider.name != "jev":
            print(
                "shadow needs Jev (SOVA_TYPESAFE_API_KEY): shadowing Haiku with Haiku "
                "measures nothing"
            )
            return 2
        with session_scope() as session:
            events = pending_shadow_events(session, provider.name, limit=args.limit)
            rep = shadow_score(session, provider, events)
            print(
                f"provider={rep.provider} model={rep.model} considered={rep.considered} "
                f"scored={rep.scored} skipped_cap={rep.skipped_cap} "
                f"tokens={rep.tokens_in}/{rep.tokens_out} latency_mean_ms={rep.latency_ms_mean} "
                f"errors={len(rep.errors)}" + (f" skipped={rep.skipped}" if rep.skipped else "")
            )
            for e in rep.errors[:3]:
                print(f"  error: {e}")
            if rep.rows:
                by_id = {str(e.id): e for e in events}
                print(
                    f"{'haiku':>5} {'jev':>5}  {'haiku_type':<22} {'jev_type':<22} "
                    f"{'rev':>4} {'rel':>4} {'ms':>5}  title"
                )
                for row in rep.rows:
                    ev = by_id.get(row.event_id)
                    tri = (ev.attrs.get("triage") if ev else None) or {}
                    print(
                        f"{_fmt(tri.get('importance'), 5)} {_fmt(row.importance_score, 5)}  "
                        f"{(ev.event_type if ev else '?'):<22} {(row.event_type or '?'):<22} "
                        f"{_fmt(row.needs_human_review, 4)} {_fmt(row.is_market_relevant, 4)} "
                        f"{row.latency_ms:>5}  {(ev.title[:60] if ev else row.event_id)}"
                    )
        return 0

    with session_scope() as session:  # compare
        out = compare_shadow(session, days=args.days, band=args.band)
    if args.json:
        print(json.dumps(out, indent=1, sort_keys=True))
        return 0
    imp, bandx, et = out["importance"], out["band_agreement"], out["event_type"]
    inj, lat, cost, brier = (
        out["injection_flag"],
        out["latency_ms"],
        out["cost_per_event_usd"],
        out["brier_by_band"],
    )
    print(
        f"Jev shadow vs triage (Haiku), last {out['days']} day(s) since {out['since'][:10]}: "
        f"{out['pairs']} paired event(s), models {', '.join(out['models']) or '-'}"
    )
    print(
        f"importance: pearson={imp['pearson']} mean|diff|={imp['mean_abs_diff']} "
        f"mean haiku={imp['mean_haiku']} jev={imp['mean_jev']}"
    )
    print(
        f">= {out['band']} band: agreement={bandx['agreement']} precision={bandx['precision']} "
        f"recall={bandx['recall']} (haiku high {bandx['haiku_high']}, jev high "
        f"{bandx['jev_high']}, both {bandx['both_high']}, jev-only {bandx['jev_only_high']}, "
        f"haiku-only {bandx['haiku_only_high']})"
    )
    print(
        f"event_type: exact={et['exact_agreement']} family={et['family_agreement']} (n={et['n']})"
    )
    print(
        f"injection flag: agreement={inj['agreement']} haiku={inj['haiku_flagged']} "
        f"jev={inj['jev_flagged']} both={inj['both_flagged']}"
    )
    print(f"jev latency ms: mean={lat['mean']} p50={lat['p50']} p95={lat['p95']}")
    print(
        f"cost/event usd: jev={cost['jev']} haiku={cost['haiku']} "
        f"haiku/jev={cost['ratio_haiku_over_jev']}"
    )
    print(
        f"brier by band ({brier['n_events_with_scored_predictions']} event(s) with scored "
        "predictions):"
    )
    for who in ("haiku", "jev"):
        hi, lo = brier[who]["high"], brier[who]["low"]
        print(
            f"  {who:<6} high n={hi['n']} mean={hi['mean_brier']}  "
            f"low n={lo['n']} mean={lo['mean_brier']}"
        )
    jo, ho = brier["jev_only_high"], brier["haiku_only_high"]
    print(
        f"  jev-only-high n={jo['n']} mean={jo['mean_brier']}  "
        f"haiku-only-high n={ho['n']} mean={ho['mean_brier']}"
    )
    return 0


def cmd_api(args: argparse.Namespace) -> int:
    """`sova api [--reload] [--host H] [--port N]`: uvicorn on `Settings.api_host:api_port`
    (SOVA_API_HOST / SOVA_API_PORT; default 127.0.0.1:8000 - loopback only, the
    loopback-only exposure rule). `make api` calls this; compose passes its own --host
    because inside the container the published port is bound to 127.0.0.1 on the host."""
    import uvicorn

    settings = get_settings()
    host = args.host or settings.api_host
    port = int(args.port or settings.api_port)
    if host not in ("127.0.0.1", "localhost", "::1"):
        print(
            f"WARNING: binding the API to {host} exposes it beyond this machine; keep "
            "SOVA_API_HOST=127.0.0.1 unless you have put authentication in front of it",
            file=sys.stderr,
        )
    print(f"sova api: http://{host}:{port} (reload={'on' if args.reload else 'off'})")
    uvicorn.run("sova.api.main:app", host=host, port=port, reload=bool(args.reload))
    return 0


def cmd_worker(args: argparse.Namespace) -> int:
    """Worker supervision (docs/operations.md "Start, stop, pause").

    status  the heartbeat file the worker rewrites every minute (age, pid/host, db as the
            worker sees it, next scheduled jobs) plus the last agent_runs row per scheduled
            job; exit 1 when the heartbeat is missing or stale (> 3 min).
    health  one line + exit 0/1 on the heartbeat alone (what the compose healthcheck runs).
    """
    from sova.worker import heartbeat as hb
    from sova.worker import status as ws

    path = hb.heartbeat_path()
    if args.action == "health":
        return hb.check(path, max_age_s=args.max_age)
    beat = hb.read_heartbeat(path)
    last_runs: list[dict] | None = None
    db_error = None
    repeated: list[dict] = []
    try:
        with session_scope() as session:
            last_runs = ws.last_runs_per_job(session, limit=args.limit)
            try:
                repeated = ws.repeated_rejections(session)
            except Exception as exc:  # a summary, never a reason to hide the status table
                repeated = []
                logging.getLogger("sova.cli").debug("repeated_rejections unavailable: %s", exc)
    except Exception as exc:
        db_error = f"{type(exc).__name__}: {str(exc).splitlines()[0][:160]}"
    text, healthy = ws.render(beat, path, last_runs, db_error=db_error, max_age_s=args.max_age)
    print(text)
    for line in ws.render_repeated_rejections(repeated):
        print(line)
    try:  # call_follower exits are retried once a session, so they never repeat 3x in 24 h
        from sova.strategies import call_follower as cf

        with session_scope() as session:
            for line in cf.render_overdue(cf.overdue_positions(session)):
                print(line)
    except Exception as exc:  # a summary, never a reason to hide the status table
        logging.getLogger("sova.cli").debug("call_follower overdue unavailable: %s", exc)
    return 0 if healthy else 1


def cmd_forecast(args: argparse.Namespace) -> int:
    """`sova forecast run|show|compare`: model-only forecasts (the persistence baseline;
    the TimesFM sidecar was removed on 2026-12-05) registered as predictions the scorer
    grades; `show <symbol>` lists them with the evaluator's reading (context, deciles at h,
    P(up/neutral/down), the call) and outcomes; `compare [--days N] [--symbols A,B]` is the
    like-for-like table over every stored forecast agent, the historical `forecast.timesfm`
    rows included (3-way Brier, CRPS, coverage, paired difference), and the gate verdict
    (intelligence/forecast_agent.py, intelligence/forecast_eval.py)."""
    import json

    from sova.intelligence.forecast_agent import run_forecast, show_forecasts, universe_symbols

    if args.action == "compare":
        return _forecast_compare(args)
    from sova.providers.forecast import ForecastUnavailable, get_forecast_provider

    settings = get_settings()
    if args.action == "show":
        if not args.symbol:
            print("show needs a symbol: sova forecast show SPY")
            return 2
        with session_scope() as session:
            rows = show_forecasts(session, args.symbol, limit=args.limit)
        if args.json:
            print(json.dumps(rows, indent=2, default=str))
            return 0
        if not rows:
            print(f"no forecast predictions for {args.symbol}")
            return 0
        print(f"{args.symbol}: {len(rows)} forecast prediction(s), newest first")
        for r in rows:
            q = (
                f" q10 {r['q10']:.2f} q90 {r['q90']:.2f}"
                if r.get("q10") is not None and r.get("q90") is not None
                else ""
            )
            outcome = ""
            if r["status"] == "scored":
                verdict = "HIT" if r["hit"] else "miss"
                outcome = f" -> {verdict} ret {r['return_pct']:+.2f}% brier {r['brier']:.3f}"
            elif r["status"] != "open":
                outcome = f" -> {r['status']}"
            print(
                f"  {r['registered_at'][:16]} {r['agent']:<20} {r['direction']:<7} "
                f"conf {r['confidence']:.2f} last {float(r['last_close'] or 0):.2f} -> "
                f"median {float(r['median'] or 0):.2f} ({float(r['median_move_pct'] or 0):+.2f}%)"
                f"{q} until {r['horizon_end'][:16]}{outcome}"
            )
            ctx = (
                f"{r['context_bars']} closes"
                + (f" (cap {r['context_requested']})" if r.get("context_requested") else "")
                if r.get("context_bars") is not None
                else "context n/a"
            )
            print(
                f"      model {r['model'] or '?'}; context {ctx}; horizon "
                f"{r['horizon_sessions'] if r['horizon_sessions'] is not None else '?'} sessions "
                f"from {(r['horizon_start'] or '?')[:16]}; band +/-{r['band_pct']:.1f}%"
            )
            if r.get("p_up") is not None:
                print(
                    f"      P(up) {r['p_up']:.3f}  P(neutral) {r['p_neutral']:.3f}  "
                    f"P(down) {r['p_down']:.3f}  -> registered call: {r['direction']} @ "
                    f"{r['confidence']:.2f}"
                )
            else:
                print(f"      evaluator: {r.get('eval_error') or 'no probabilities'}")
            if r["status"] == "scored" and r.get("brier3") is not None:
                cov = {True: "inside", False: "outside", None: "n/a"}[r.get("covered_10_90")]
                print(
                    f"      realized {r['realized_close']:.2f} ({r['realized_class']}): "
                    f"3-way Brier {r['brier3']:.3f}  CRPS {r['crps_pct']:.3f}%  "
                    f"10-90% band: {cov}"
                )
            print(f'      claim: "{r["claim"]}"')
        return 0

    # run
    symbols = [s.strip() for s in (args.symbols or "").split(",") if s.strip()]
    if not symbols:
        symbols = universe_symbols(settings.forecast_universe)
    horizon = args.horizon or settings.forecast_horizon_sessions
    providers = [get_forecast_provider(settings, args.provider)]
    rc = 0
    with session_scope() as session:
        if args.refresh:
            _refresh_daily_bars(session, symbols, settings)
        for prov in providers:
            try:
                rep = run_forecast(
                    session,
                    prov,
                    symbols=symbols,
                    horizon=horizon,
                    trigger="manual",
                    dry_run=args.dry_run,
                )
            except ForecastUnavailable as exc:
                print(f"forecast.{prov.name}: UNAVAILABLE - {exc}")
                rc = 1
                continue
            if args.json:
                print(json.dumps(rep.as_dict(), indent=2, default=str))
                continue
            c = rep.as_dict()["counts"]
            print(
                f"{rep.agent_key}  model={rep.model}  horizon={rep.horizon}  "
                f"registered={c['registered']} skipped={c['skipped']} duplicates={c['duplicates']} "
                f"errors={c['errors']}  inference={rep.inference_ms}ms total={rep.seconds:.1f}s"
                + ("  [dry run]" if rep.dry_run else "")
            )
            for r in rep.registered:
                qh = r["quantiles_at_h"]
                band = (
                    f"[{r['magnitude_min_pct'] if r['magnitude_min_pct'] is not None else '-'}, "
                    f"{r['magnitude_max_pct']:.2f}%]"
                )
                print(
                    f"  {r['symbol']:<12} {r['direction']:<7} conf {r['confidence']:.2f}  "
                    f"last {r['last_close']:.2f} -> median {r['median']:.2f} "
                    f"({r['median_move_pct']:+.2f}%)  q10 {qh['0.1']:.2f} q90 {qh['0.9']:.2f}  "
                    f"band {band}  until {r['horizon_end'][:16]}  {r['prediction_id'] or ''}"
                )
            for sym, why in rep.skipped.items():
                print(f"  skipped {sym}: {why}")
            for sym, pid in rep.duplicates.items():
                print(f"  duplicate {sym}: already registered as {pid}")
            for sym, err in rep.errors.items():
                print(f"  error {sym}: {err}")
    return rc


def _refresh_daily_bars(session, symbols: list[str], settings, days: int = 60) -> None:
    """`sova forecast run --refresh`: pull the last `days` of 1d bars for `symbols` through
    the market-data chain so the forecast anchors on today's close."""
    from sova.ingestion.marketdata.service import resolve_instrument, upsert_bars
    from sova.ingestion.registry import build_market_data

    chain = build_market_data(settings)
    end = datetime.now(UTC)
    start = end - timedelta(days=days)
    for sym in symbols:
        inst = resolve_instrument(session, sym, create=False)
        if inst is None:
            print(f"  refresh {sym}: no instrument row")
            continue
        try:
            bars = chain.get_bars(sym, "1d", start, end, asset_class=inst.asset_class)
            n = upsert_bars(session, inst, "1d", bars, chain.last_source or "unknown")
            print(f"  refresh {sym}: {n} bars via {chain.last_source}")
        except Exception as exc:
            print(f"  refresh {sym}: failed ({type(exc).__name__}: {exc})")
    session.flush()


def _fmt(v, spec: str = ".3f", none: str = "-") -> str:
    return none if v is None else format(v, spec)


def _forecast_compare(args: argparse.Namespace) -> int:
    """`sova forecast compare [--days N] [--symbols A,B] [--json]`: the stored TimesFM rows
    (agent `forecast.timesfm`, no longer produced since 2026-11-22) vs the persistence
    null like for like (intelligence/forecast_eval.py) - per-agent and per-symbol 3-way Brier,
    CRPS, 10-90 % coverage and directional hit rate over scored rows, the paired difference
    with a bootstrap 90 % CI, the gate verdict, and the open predictions' standing labelled
    UNSCORED. Computes on read; stores nothing."""
    import json

    from sova.intelligence.forecast_eval import compare

    days = args.days if args.days and args.days > 0 else None
    symbols = [s.strip() for s in (args.symbols or "").split(",") if s.strip()] or None
    model = (getattr(args, "model", "") or "").strip() or None
    with session_scope() as session:
        out = compare(session, days=days, symbols=symbols, model=model)
    if args.json:
        print(json.dumps(out, indent=2, default=str))
        return 0
    scope = f"last {days} days" if days else "all rows"
    scope += f", symbols {','.join(symbols)}" if symbols else ""
    scope += f", model {model}*" if model else ""
    if out.get("models"):
        print(
            "TimesFM rows per sidecar model: "
            + "; ".join(
                f"{m}: {c['scored']} scored / {c['open']} open"
                for m, c in sorted(out["models"].items())
            )
            + ("" if model else "  (pooled - pass --model <prefix> to judge one model)")
        )
    print(
        f"Forecast compare ({scope}) as of {out['as_of'][:16]} UTC; "
        f"band +/-{out['band_pct']:.1f}%; {out['rows']} forecast prediction(s), "
        f"{out['scored']['n']} scored"
    )
    gate = out["gate"]
    if out["scored"]["n"] == 0:
        first = out.get("first_open_horizon_end")
        msg = "No scored forecast rows yet - nothing to compare."
        if first:
            msg += (
                f" The first open horizon ends {first[:16]} UTC; `sova score` grades it once "
                "that session's daily bar is stored."
            )
        print(msg)
    else:
        print("\nPer agent (scored rows):")
        print(
            f"  {'agent':<22} {'n':>4} {'Brier3':>7} {'CRPS%':>7} {'cov10-90':>8} {'dir n':>5} "
            f"{'dir hit':>7} {'scr hit':>7} {'scr Brier':>9}"
        )
        for agent, a in out["scored"]["by_agent"].items():
            print(
                f"  {agent:<22} {a['n']:>4} {_fmt(a['brier3_mean'], '.4f'):>7} "
                f"{_fmt(a['crps_pct_mean']):>7} {_fmt(a['coverage_10_90'], '.2f'):>8} "
                f"{a['directional_n']:>5} {_fmt(a['directional_hit_rate'], '.2f'):>7} "
                f"{_fmt(a['scorer_hit_rate'], '.2f'):>7} {_fmt(a['scorer_brier_mean']):>9}"
            )
        print("\nPer symbol (scored rows):")
        print(
            f"  {'symbol':<13} {'agent':<22} {'n':>4} {'Brier3':>7} {'CRPS%':>7} {'cov10-90':>8} "
            f"{'dir n':>5} {'dir hit':>7}"
        )
        for agent, table in out["scored"]["by_symbol"].items():
            for sym, a in table.items():
                print(
                    f"  {sym:<13} {agent:<22} {a['n']:>4} {_fmt(a['brier3_mean'], '.4f'):>7} "
                    f"{_fmt(a['crps_pct_mean']):>7} {_fmt(a['coverage_10_90'], '.2f'):>8} "
                    f"{a['directional_n']:>5} {_fmt(a['directional_hit_rate'], '.2f'):>7}"
                )
        pr = out["paired"]
        print(f"\nPaired {pr['a']} - {pr['b']} (n={pr['n']}; negative = TimesFM better):")
        for label, key in (("3-way Brier", "brier3"), ("CRPS%", "crps_pct")):
            s = pr[key]
            ci = s.get("ci90")
            ci_txt = f"90% CI [{ci[0]:+.4f}, {ci[1]:+.4f}]" if ci else "90% CI n/a"
            print(
                f"  {label:<12} mean {_fmt(s['mean_diff'], '+.4f'):>8}  {ci_txt}  "
                f"{_fmt(s['share_negative'], '.0%')} of pairs negative"
            )
        for sym, s in pr["by_symbol"].items():
            print(
                f"    {sym:<13} n={s['brier3']['n']:<3} "
                f"Brier3 {_fmt(s['brier3']['mean_diff'], '+.4f')}  "
                f"CRPS% {_fmt(s['crps_pct']['mean_diff'], '+.4f')}"
            )
    print(f"\nGate: {gate['status']} - {gate['reason']}")
    print(f"  rule: {gate['rule']}")
    if out["open"]:
        print(
            f"\nOpen predictions ({len(out['open'])}) - UNSCORED: latest stored close vs the "
            "model's median; a snapshot, not a result"
        )
        print(
            f"  {'symbol':<13} {'agent':<22} {'call':<8} {'conf':>4} {'last':>10} {'median':>10} "
            f"{'move':>7} {'P(up/neu/dn)':>16} {'latest':>10} {'so far':>7}  standing / until"
        )
        for r in out["open"]:
            probs = (
                f"{r['p_up']:.2f}/{r['p_neutral']:.2f}/{r['p_down']:.2f}"
                if r.get("p_up") is not None
                else "-"
            )
            print(
                f"  {r['symbol']:<13} {r['agent']:<22} {r['direction']:<8} {r['confidence']:>4.2f} "
                f"{_fmt(r['last_close'], '.2f'):>10} {_fmt(r['median'], '.2f'):>10} "
                f"{_fmt(r['median_move_pct'], '+.2f'):>6}% {probs:>16} "
                f"{_fmt(r['latest_close'], '.2f'):>10} {_fmt(r['move_so_far_pct'], '+.2f'):>6}%  "
                f"{r['standing']} / {r['horizon_end'][:16]}"
            )
    if out["skipped"]:
        print(f"\nRows the evaluator could not read ({len(out['skipped'])}):")
        for s in out["skipped"]:
            print(f"  {s['symbol']:<13} {s['agent']:<22} {s['prediction_id']}: {s['reason']}")
    return 0


def cmd_agents(args: argparse.Namespace) -> int:
    """Model routing for every model-calling agent (intelligence/models.py).

    `sova agents list [--all] [--days N]` prints, per agent: key, kind, the DB override
    (`agents.default_model`), the model it would call right now and where that comes from
    (db | provider_default), runs and priced spend in the last N days (`cost.spend`, list
    prices).
    `sova agents set-model <agent_key> <model_id|default>` writes `agents.default_model`
    ("default" clears it) and audits `agent.model_changed`. Precedence: DB > provider default.
    """
    from sova.intelligence.models import AGENT_REGISTRY, list_agents, set_agent_model

    settings = get_settings()
    if args.action == "list":
        with session_scope() as session:
            rows = list_agents(session, settings, days=args.days, include_all=args.all)
        width = max([len(r["key"]) for r in rows] + [len("agent")])
        mw = max([len(r["effective_model"] or "-") for r in rows] + [len("effective model")])
        print(
            f"{'agent':<{width}}  {'kind':<12} {'db default_model':<40} {'effective model':<{mw}} "
            f"{'source':<16} {'runs':>5} {f'${args.days}d':>9}"
        )
        for r in rows:
            print(
                f"{r['key']:<{width}}  {r['kind']:<12} {(r['default_model'] or '-'):<40} "
                f"{(r['effective_model'] or '-'):<{mw}} {r['source']:<16} {r['runs']:>5} "
                f"{r['spend_usd']:>9.4f}"
            )
        from sova.intelligence.models import provider_default_model

        default_model = provider_default_model(settings) or "-"
        print(
            f"provider {settings.llm_provider}, default model {default_model}; change one agent "
            "with `sova agents set-model <agent_key> <model_id|default>` (DB override > default)"
            + ("" if args.all else "; --all lists every agents row")
        )
        return 0
    if not args.agent_key or not args.model:
        print("usage: sova agents set-model <agent_key> <model_id|default>")
        print("model-calling agents: " + ", ".join(sorted(AGENT_REGISTRY)))
        return 2
    with session_scope() as session:
        try:
            res = set_agent_model(
                session, args.agent_key, args.model, actor_id="owner:cli", settings=settings
            )
        except KeyError as exc:
            print(f"error: {exc.args[0]}")
            return 2
    eff = res["effective"]
    print(
        f"{res['key']}: default_model {res['before'] or '-'} -> {res['after'] or '- (cleared)'}; "
        f"effective now {eff['model'] or '-'} ({eff['source']}); audited agent.model_changed"
    )
    if not res["price_known"]:
        print(
            f"note: {res['after']!r} is not in cost.PRICE_TABLE; the ledger prices it at "
            "SOVA_LLM_DEFAULT_PRICE_IN/OUT_PER_M until a row is added"
        )
    return 0


def cmd_gateway(args: argparse.Namespace) -> int:
    """`sova gateway [--port N] [--no-dashboard] [--dev] [--db-wait S]`: the API and the
    built dashboard in one foreground process on 127.0.0.1:<port> (sova.gateway). The
    scheduler is the compose worker (`make worker-up`), never this process (S8)."""
    from sova.gateway import GatewayOptions, run_gateway

    opts = GatewayOptions(
        port=int(args.port or 0),
        host=args.host or "",
        dashboard=not args.no_dashboard,
        dev=bool(args.dev),
        db_wait_s=args.db_wait if args.db_wait is not None else None,
        start_db=not getattr(args, "no_db_start", False),
    )
    return run_gateway(opts)


def cmd_setup(args: argparse.Namespace) -> int:
    """`sova setup [--non-interactive] [--skip-llm] [--skip-dashboard]` (sova.ops.setup)."""
    from sova.ops.setup import SetupOptions, run_setup

    return run_setup(
        SetupOptions(
            non_interactive=bool(args.non_interactive),
            skip_llm=bool(args.skip_llm),
            skip_dashboard=bool(args.skip_dashboard),
            db_wait_s=int(args.db_wait),
        )
    )


def cmd_doctor(args: argparse.Namespace) -> int:
    """`sova doctor [--llm]` (sova.ops.doctor): exit 1 when any check FAILs."""
    from sova.ops.doctor import main as doctor_main

    return doctor_main(llm=bool(args.llm))


def cmd_macro_event(args: argparse.Namespace) -> int:
    """`sova macro-event run --event "..." [--symbols A,B] [--terms t1,t2] [--since-hours 36]
    [--max-calls 4] [--dry-run] [--provider ...]`: the on-demand macro-event SOP (one model
    call, bull-or-bear calls on the hedge universe, predictions registered, report under
    data/reports/macro-event/). `--dry-run` rolls the DB writes back and writes no file.
    `sova macro-event list` prints the stored reports, newest first."""
    from sova.intelligence import macro_event as me

    if args.action == "list":
        paths = me.list_reports()
        if not paths:
            print(f"no macro-event reports under {me.DEFAULT_REPORT_DIR}")
            return 1
        for p in paths:
            print(p)
        return 0
    symbols = [s for s in (args.symbols or "").replace(";", ",").split(",") if s.strip()]
    terms = [t for t in (args.terms or "").split(",") if t.strip()]
    cfg: dict = {}
    if args.since_hours is not None:
        cfg["since_hours"] = args.since_hours
    if args.max_calls is not None:
        cfg["max_calls"] = args.max_calls
    if args.horizon is not None:
        cfg["horizon_sessions"] = args.horizon
    llm = _llm_for(args)
    with session_scope() as session:
        sp = session.begin_nested() if args.dry_run else None
        try:
            run = me.run_macro_event(
                session,
                llm,
                event_text=args.event,
                symbols=symbols or None,
                terms=terms or None,
                cfg=cfg,
                write_file=not args.dry_run,
            )
        except ValueError as exc:
            if sp is not None:
                sp.rollback()
            print(f"error: {exc}")
            return 2
        if sp is not None:
            sp.rollback()
        print(run.report_md)
        if run.report_path:
            print(f"-- report {run.report_path}")
        if args.dry_run:
            print("-- dry run: predictions, pack event and agent run rolled back; no file written")
    return 1 if run.llm_error else 0


def cmd_themes(args: argparse.Namespace) -> int:
    """`sova themes [show|update]`: the cross-event theme layer (intelligence/themes.py).
    `show` (default) prints the tracked themes with their causal chain, history links, the
    watch list with what later events matched it (hit rate) and the GDELT attention reading;
    `update` runs one pass now (1 + up to `themes_max_analyses` model calls); `attention`
    runs the GDELT attention step (no model call; minutes, calls are 30 s apart);
    `duplicates` lists active theme pairs with similar centroids; `merge --keep T-.. --drop
    T-..` files one theme's events under another and retires it."""
    from datetime import UTC, datetime

    from sqlalchemy import select

    from sova.intelligence.theme_attention import format_attention, latest_attention
    from sova.intelligence.themes import (
        _ref,
        find_theme,
        merge_themes,
        similar_theme_pairs,
        update_themes,
        watch_hit_rates,
        watch_item_status,
        watch_items_with_hits,
    )
    from sova.models import Event, Theme, ThemeEvent
    from sova.worker.jobs import theme_attention_step, theme_kwargs

    if args.action == "duplicates":
        with session_scope() as session:
            pairs = similar_theme_pairs(session, args.min_similarity)
            for sim, a, b in pairs:
                print(f"{sim:.2f}  {_ref(a)} {a.title[:60]}\n      {_ref(b)} {b.title[:60]}")
            if not pairs:
                print(f"no active theme pair at or above {args.min_similarity:.2f}")
        return 0
    if args.action == "merge":
        with session_scope() as session:
            keep = find_theme(session, args.keep or "")
            drop = find_theme(session, args.drop or "")
            if keep is None or drop is None or keep.id == drop.id:
                print("give two different themes: --keep T-xxxxxxxx --drop T-xxxxxxxx")
                return 1
            moved = merge_themes(session, keep, drop, datetime.now(UTC))
            print(f"{_ref(drop)} retired into {_ref(keep)}: {moved} event(s) moved")
        return 0
    s = get_settings()
    if args.action == "attention":
        att = theme_attention_step(s)
        print(
            "attention: "
            + " ".join(f"{k}={v}" for k, v in att.items() if v not in (None, [], 0, ""))
        )
    if args.action == "update":
        with session_scope() as session:
            rep = update_themes(session, _llm_for(args), **theme_kwargs(s))
        print(
            f"candidates={rep.candidates} storylines={rep.storylines} new={rep.themes_new} "
            f"merged={rep.themes_merged} dormant={rep.dormant} "
            f"touched={rep.themes_touched} reactivated={rep.themes_reactivated} "
            f"analysed={rep.analysed} predictions={len(rep.predictions)} errors={len(rep.errors)}"
            f" watch_items_new={rep.watch_items_new} watch_hits={rep.watch_hits}"
            f" watch_boosted={rep.watch_boosted}"
            + (f" skipped={rep.skipped}" if rep.skipped else "")
        )
        for e in rep.errors:
            print(f"  error: {e}")
    with session_scope() as session:
        stmt = select(Theme).order_by(Theme.status, Theme.last_event_at.desc()).limit(args.limit)
        if not args.all:
            stmt = stmt.where(Theme.status == "active")
        themes = session.execute(stmt).scalars().all()
        if not themes:
            print("no themes yet (the layer runs in every intelligence pass; `sova themes update`)")
        now = datetime.now(UTC)
        rates = watch_hit_rates(session, now, [t.id for t in themes])
        for t in themes:
            a = t.attrs or {}
            print(
                f"\n{_ref(t)} [{t.status}/{t.stage or '?'}] {t.title}  "
                f"({t.first_seen_at.date()} .. {t.last_event_at.date()})"
            )
            print(f"  cause: {t.summary or '-'}")
            for link in a.get("causal_chain", []):
                print(f"  chain: {link}")
            if a.get("affected"):
                print(
                    "  affected: "
                    + ", ".join(f"{x['symbol']} {x['direction']}" for x in a["affected"])
                )
            for x in a.get("outliers", []):
                print(f"  outlier: {x['symbol']} - {x['why']}")
            att = latest_attention(session, t, max_age_h=None)
            if att is not None:
                print(
                    f"  attention: {format_attention(att)}  "
                    f"[GDELT {att.fetched_at:%Y-%m-%d %H:%M}Z, query {att.query}]"
                )
            watch = watch_items_with_hits(session, t, limit=args.events)
            if not watch:  # an analysis from before watch items were stored as rows
                for w in a.get("watch_next", []):
                    by = f" (by {w['by_when']})" if w.get("by_when") else ""
                    print(f"  watch: {w['what']}{by}")
            for item, hits in watch:
                status = watch_item_status(item, len(hits), now)
                by = f" (by {item.by_when})" if item.by_when else ""
                print(
                    f"  watch [{status}] {item.issued_at.date()}..{item.expires_at.date()}: "
                    f"{item.what}{by}"
                )
                for hit, ev in hits[:3]:
                    print(
                        f"        hit {ev.discovered_at.date()} sim {float(hit.similarity):.2f} "
                        f"{ev.title[:100]}"
                    )
            if t.id in rates:
                r = rates[t.id]
                done = f"{r['rate_resolved']:.0%}" if r["rate_resolved"] is not None else "n/a"
                print(
                    f"  watch hit rate: {r['hit']}/{r['issued']} issued ({r['rate']:.0%}); "
                    f"{r['missed']} missed, {r['open']} still open; of closed items {done}"
                )
            rows = session.execute(
                select(ThemeEvent.role, ThemeEvent.note, Event.discovered_at, Event.title)
                .join(Event, Event.id == ThemeEvent.event_id)
                .where(ThemeEvent.theme_id == t.id)
                .order_by(ThemeEvent.role, Event.discovered_at.desc())
                .limit(args.events)
            ).all()
            for role, note, at, title in rows:
                tag = "history" if role == "antecedent" else "event  "
                print(f"  {tag} {at.date()} {title[:100]}" + (f"  <- {note}" if note else ""))
    return 0


def cmd_bars_audit(args: argparse.Namespace) -> int:
    """`sova bars-audit [--days 150] [--threshold 0.35]`: close-to-close jumps beyond the
    threshold in the stored 1d bars — the signature of an unadjusted split or a bad print
    (lessons/0020). Re-pull a hit with `sova bars <symbol> --days 400`."""
    from sova.ingestion.marketdata.service import split_like_gaps

    with session_scope() as session:
        rows = split_like_gaps(session, days=args.days, threshold=args.threshold)
    if not rows:
        print(f"no close-to-close jump beyond {args.threshold:.0%} in the last {args.days} days")
        return 0
    print(f"{'symbol':<10}{'date':<12}{'prev':>12}{'close':>12}{'chg':>9}")
    for r in rows:
        print(
            f"{r['symbol']:<10}{r['ts'].date().isoformat():<12}{r['prev_close']:>12.2f}"
            f"{r['close']:>12.2f}{r['change_pct']:>8.1f}%"
        )
    print(
        "volatility indices and 3x ETFs can move this much for real; for an ETF/stock that "
        "split, re-pull: sova bars <symbol> --days 400"
    )
    return 0


def cmd_splits(args: argparse.Namespace) -> int:
    """`sova splits sync`: look up splits for held / on-order / gapped equities and ETFs and
    apply each once to the stored bars and the paper ledger. `sova splits list`: what was
    applied (sova/execution/corporate_actions.py, lessons/0025)."""
    from sqlalchemy import select

    from sova.execution import corporate_actions
    from sova.ingestion.registry import build_market_data
    from sova.models import CorporateAction, Instrument

    with session_scope() as session:
        if args.action == "sync":
            out = corporate_actions.sync(session, chain=build_market_data(get_settings()))
            print(f"checked {out['checked']} instruments; applied {len(out['applied'])}")
            for a in out["applied"]:
                print(
                    f"  {a['symbol']} {a['ex_date']} x{a['ratio']}: lots={a['lots']} "
                    f"positions={len(a['positions'])} orders scaled={a['orders_scaled']} "
                    f"cancelled={a['orders_cancelled']} bars={a['bars']}"
                )
            for sym, err in out["errors"].items():
                print(f"  {sym}: lookup failed: {err}")
            return 0
        rows = session.execute(
            select(CorporateAction, Instrument.symbol)
            .join(Instrument, Instrument.id == CorporateAction.instrument_id)
            .order_by(CorporateAction.ex_date)
        ).all()
        for action, symbol in rows:
            print(f"{symbol:<12}{action.ex_date}  x{action.ratio:f}  applied {action.applied_at}")
        if not rows:
            print("no splits applied")
    return 0


def cmd_calls(args: argparse.Namespace) -> int:
    """`sova calls report [--since YYYY-MM-DD] [--calls]`: per source agent, the calls the
    paper call follower followed / could not express / skipped / had rejected, and their
    realised plus open P&L net of fees. `sova calls coverage [--days 30]`: what the
    proxy / inverse maps can express for the followed agents' recent calls. `sova calls
    init [--target-pct 30]`: create the strategy row (status backtest) and an owner base
    allocation for this strategy only; promotion stays `sova paper promote`."""
    from sova.execution import portfolio as pf
    from sova.execution.registry import ensure_strategy_row
    from sova.strategies import call_follower as cf

    with session_scope() as session:
        if args.action == "coverage":
            print(cf.format_coverage(cf.expression_coverage(session, days=args.days)))
            return 0
        portfolio = pf.ensure_default_portfolio(session)
        if args.action == "init":
            row = ensure_strategy_row(session, cf.CallFollower)
            alloc = _ensure_base_allocation(session, portfolio, row, args.target_pct)
            print(
                f"strategy {row.key} status={row.status} target={alloc.target_pct}% "
                f"[{alloc.min_pct}-{alloc.max_pct}] portfolio={portfolio.name}"
            )
            return 0
        since = None
        if args.since:
            since = datetime.strptime(args.since, "%Y-%m-%d").replace(tzinfo=UTC)
        report = cf.follow_report(session, portfolio, since=since)
        print(cf.format_report(report, show_calls=args.calls))
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.WARNING)
    parser = argparse.ArgumentParser(
        prog="sova", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("check-sources", help="probe configured sources")
    p.add_argument("--strict", action="store_true", help="exit 1 if any source fails")
    p.add_argument(
        "--news-filter", default="", help="only probe news sources whose name contains this"
    )
    p.set_defaults(fn=cmd_check_sources)

    p = sub.add_parser("check-llm", help="one tiny chat + embedding call on the configured LLM")
    p.set_defaults(fn=cmd_check_llm)

    p = sub.add_parser("skills", help="list skill versions or promote one")
    p.add_argument("action", choices=["list", "promote"])
    p.add_argument("key", nargs="?")
    p.add_argument("--version", type=int)
    p.add_argument(
        "--unevaluated-ack",
        action="store_true",
        help="promote a reviewer draft that was never measured (same as Review's tick)",
    )
    p.add_argument("--reason", default="", help="recorded on the audit row")
    p.set_defaults(fn=cmd_skills)

    p = sub.add_parser("calendar", help="market session ribbon, or --year N for holidays")
    p.add_argument("--year", type=int)
    p.add_argument("--market", default="", help="comma-separated market keys (default all)")
    p.set_defaults(fn=cmd_calendar)

    for name, fn, help_ in (
        ("triage", cmd_triage, "LLM-triage untriaged events (importance, type, horizon)"),
        ("embed", cmd_embed, "embed events, collapse near-duplicates, surface historical links"),
    ):
        p = sub.add_parser(name, help=help_)
        p.add_argument("--limit", type=int, default=60)
        p.add_argument(
            "--provider", default="", help="override SOVA_LLM_PROVIDER (bedrock|ollama|echo)"
        )
        p.set_defaults(fn=fn)

    p = sub.add_parser("research", help="run a research swarm on one event")
    p.add_argument("event_id")
    p.add_argument("--max-predictions", type=int, default=5)
    p.add_argument("--provider", default="")
    p.set_defaults(fn=cmd_research)

    p = sub.add_parser("swarm", help="consume queued event.triaged messages -> research swarms")
    p.add_argument("--max", type=int, default=1, help="swarms to run this invocation")
    p.add_argument("--provider", default="")
    p.set_defaults(fn=cmd_swarm)

    p = sub.add_parser("score", help="score matured predictions and print calibration")
    p.add_argument("--by", choices=["agent", "strategy"], default="agent")
    p.add_argument("--mode", default="live")
    p.set_defaults(fn=cmd_score)

    p = sub.add_parser(
        "retrodict", help="replay a historical moment with a time cutoff and score it"
    )
    p.add_argument("--as-of", required=True, help="ISO timestamp, e.g. 2026-06-10T08:00:00+00:00")
    p.add_argument("--hours", type=int, default=48)
    p.add_argument("--max-events", type=int, default=5)
    p.add_argument("--label", default="")
    p.add_argument(
        "--min-importance",
        type=float,
        default=None,
        help="only replay events with triage importance >= this",
    )
    p.add_argument(
        "--horizon-cap-days",
        type=int,
        default=30,
        help="predictions with longer horizons are recorded but not scored",
    )
    p.add_argument("--now", default="", help="score as of this ISO time (default: real now)")
    p.add_argument("--fixture", default="", help="load a synthetic episode JSON first (smoke runs)")
    p.add_argument("--provider", default="")
    p.set_defaults(fn=cmd_retrodict)

    p = sub.add_parser("seed", help="load the domain seed pack")
    p.add_argument(
        "--force-skills",
        action="store_true",
        help="activate the seed file's version even where the owner chose another one",
    )
    p.set_defaults(fn=cmd_seed)

    p = sub.add_parser(
        "ingest",
        help="ingest news into documents/events (API budgets are per-process: repeated "
        "CLI runs are not capped, the worker is)",
    )
    p.add_argument("--source", default="", help="only sources whose name contains this")
    p.add_argument("--hours", type=int, default=0, help="only items newer than N hours (0 = all)")
    p.add_argument("--limit", type=int, default=100)
    p.set_defaults(fn=cmd_ingest)

    p = sub.add_parser("bars", help="fetch and store bars for a symbol")
    p.add_argument("symbol")
    p.add_argument("--timeframe", default="1d")
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--asset-class", default="equity")
    p.set_defaults(fn=cmd_bars)

    p = sub.add_parser(
        "broker", help="paper-broker probes (read-only): check | account | positions"
    )
    p.add_argument("action", choices=["check", "account", "positions"])
    p.add_argument(
        "--broker",
        choices=["sim", "alpaca_paper"],
        default=None,
        help="default: alpaca_paper when Alpaca keys are configured, else sim",
    )
    p.set_defaults(fn=cmd_broker)

    p = sub.add_parser(
        "paper",
        help="paper portfolio: init | run <strategy> | fill | status | promote <strategy>",
    )
    p.add_argument("action", choices=["init", "run", "fill", "status", "promote", "flatten"])
    p.add_argument("strategy_key", nargs="?")
    p.add_argument(
        "--broker",
        choices=["sim", "alpaca_paper"],
        default="sim",
        help="run/fill: sim (default, strict market hours) | alpaca_paper (async fills, "
        "reconciled on the next run/fill)",
    )
    p.add_argument(
        "--allow-closed",
        action="store_true",
        help="sim only: fill market orders even while the market is closed (smoke runs)",
    )
    p.add_argument(
        "--capital", type=Decimal, default=Decimal("100000"), help="init: initial capital"
    )
    p.add_argument("--reserve", type=Decimal, default=Decimal("20000"), help="init: owner reserve")
    p.add_argument(
        "--target-pct",
        type=Decimal,
        default=Decimal("10"),
        help="init: default owner base target per strategy when none exists",
    )
    p.add_argument("--to", default="paper", choices=["backtest", "paper", "paused", "retired"])
    p.add_argument(
        "--force",
        action="store_true",
        help="promote: override the backtest gate (latest row must be 'succeeded' with "
        "trades); audited as strategy.promote_forced",
    )
    p.add_argument("--last", type=int, default=10, help="status: decisions to show")
    p.add_argument(
        "--intraday",
        action="store_true",
        help="run: dispatch today's intraday bars (on_bar) + flatten rules instead of "
        "on_schedule; the sim broker fills at the bar close +/- slippage",
    )
    p.set_defaults(fn=cmd_paper)

    p = sub.add_parser(
        "backtest", help="deterministic 1d backtest, next-open execution, null baselines"
    )
    p.add_argument("strategy_key")
    p.add_argument("--start", required=True, help="YYYY-MM-DD")
    p.add_argument("--end", required=True, help="YYYY-MM-DD")
    p.add_argument(
        "--universe", default="", help="comma-separated symbols (default: strategy config)"
    )
    p.add_argument("--persist", action="store_true", help="keep the bt: portfolio and its chain")
    p.add_argument("--capital", type=Decimal, default=Decimal("100000"))
    p.add_argument("--slippage-bps", type=Decimal, default=Decimal("5"))
    p.add_argument("--no-backfill", action="store_true", help="use stored bars only (no network)")
    p.set_defaults(fn=cmd_backtest)

    p = sub.add_parser(
        "allocate", help="allocator targets: show, set, reserve, or review [--apply]"
    )
    p.add_argument("action", choices=["show", "review", "set", "reserve"])
    p.add_argument("strategy", nargs="?", default="", help="set: strategy key")
    p.add_argument("--amount", type=Decimal, default=None, help="reserve: cash to keep back")
    p.add_argument("--target-pct", type=float, default=None, help="set: owner base target, %%")
    p.add_argument("--portfolio", default="", help="portfolio name (default: oldest active)")
    p.add_argument("--apply", action="store_true", help="review: write system allocation rows")
    p.set_defaults(fn=cmd_allocate)

    p = sub.add_parser(
        "strategy",
        help="owner strategy intake: elicit <path> -> docs/strategies/<key>-spec.md | list-intake",
    )
    p.add_argument("action", choices=["elicit", "list-intake"])
    p.add_argument("path", nargs="?", help="elicit: intake file (text/Markdown)")
    p.add_argument("--key", default="", help="elicit: strategy key (default: from the filename)")
    p.add_argument("--out", default="", help="elicit: output directory (default docs/strategies)")
    p.add_argument(
        "--provider",
        default="",
        help="override SOVA_LLM_PROVIDER (bedrock|ollama|echo=offline stub)",
    )
    p.set_defaults(fn=cmd_strategy)

    p = sub.add_parser(
        "intraday",
        help="intraday bars <symbols> | run <strategy> | flatten [<strategy>] | "
        "backtest <strategy> --start --end (5m replay, proxy decision)",
    )
    p.add_argument("action", choices=["bars", "run", "flatten", "backtest"])
    p.add_argument("target", nargs="?", help="bars: SYM,SYM,... ; run/flatten/backtest: key")
    p.add_argument("--timeframe", default="5m", choices=["1m", "5m", "15m", "1h"])
    p.add_argument("--sessions", type=int, default=1, help="bars: sessions back to fetch")
    p.add_argument("--now", default="", help="run/flatten: as-of time (ISO, default now)")
    p.add_argument("--dry-run", action="store_true", help="run/flatten: roll back afterwards")
    p.add_argument("--no-risk", action="store_true", help="run: skip the risk engine (replay)")
    p.add_argument(
        "--allow-closed", action="store_true", help="run: sim fills while the market is closed"
    )
    p.add_argument("--start", default="", help="backtest: YYYY-MM-DD")
    p.add_argument("--end", default="", help="backtest: YYYY-MM-DD")
    p.add_argument("--persist", action="store_true", help="backtest: keep the bt: portfolio")
    p.add_argument("--capital", type=Decimal, default=Decimal("100000"))
    p.add_argument("--slippage-bps", type=Decimal, default=Decimal("5"))
    p.add_argument("--no-backfill", action="store_true", help="backtest: stored bars only")
    p.set_defaults(fn=cmd_intraday)

    p = sub.add_parser(
        "cost", help="LLM spend from agent_runs: today | month [--by agent|model|day]"
    )
    p.add_argument("period", choices=["today", "month"])
    p.add_argument("--by", choices=["agent", "model", "day"], default="agent")
    p.set_defaults(fn=cmd_cost)

    p = sub.add_parser(
        "decision",
        help="Jev decision-model shadow trial: probe '<text>' [--event ID] | shadow [--limit N] "
        "| compare [--days N] (docs/research/jev-typesafe-2026-10.md)",
    )
    p.add_argument("action", choices=["probe", "shadow", "compare"])
    p.add_argument("text", nargs="?", help="probe: the state text to judge (public text only)")
    p.add_argument(
        "--event", default="", help="probe: use a stored event's triage block as the state"
    )
    p.add_argument("--limit", type=int, default=20, help="shadow: events to score now")
    p.add_argument("--days", type=int, default=14, help="compare: UTC days to include")
    p.add_argument("--band", type=float, default=0.6, help="compare: promotion band (triage 0.6)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--provider", default="", help="LLM adapter override (bedrock|ollama|echo)")
    p.set_defaults(fn=cmd_decision)

    p = sub.add_parser(
        "worker",
        help="supervision: status (heartbeat age, next jobs, last run per job; exit 1 when "
        "stale) | health (heartbeat only, exit 0/1; the compose healthcheck)",
    )
    p.add_argument("action", choices=["status", "health"])
    p.add_argument(
        "--max-age", type=int, default=180, help="seconds before a heartbeat counts as stale"
    )
    p.add_argument("--limit", type=int, default=60, help="status: jobs to list")
    p.set_defaults(fn=cmd_worker)

    p = sub.add_parser(
        "forecast",
        help="model-only forecasts: run [--symbols A,B] [--horizon N] [--provider persistence] "
        "[--refresh] [--dry-run] | show <symbol> | "
        "compare [--days N] [--symbols A,B] (stored TimesFM rows vs the persistence null)",
    )
    p.add_argument("action", choices=["run", "show", "compare"])
    p.add_argument("symbol", nargs="?", help="show: the symbol to list")
    p.add_argument(
        "--days",
        type=int,
        default=0,
        help="compare: only predictions registered in the last N days (default all)",
    )
    p.add_argument(
        "--symbols",
        default="",
        help="run/compare: comma-separated symbols (run defaults to the forecast universe)",
    )
    p.add_argument("--horizon", type=int, default=0, help="run: sessions ahead (default setting)")
    p.add_argument(
        "--model",
        default="",
        help="compare: only the stored TimesFM rows whose attrs.model starts with this prefix "
        "(e.g. google/timesfm-3.0); default pools every model",
    )
    p.add_argument(
        "--provider",
        default="",
        choices=["", "persistence"],
        help="run: which forecaster; persistence is the only one (and the default)",
    )
    p.add_argument(
        "--refresh", action="store_true", help="run: pull the last 60 days of 1d bars first"
    )
    p.add_argument(
        "--dry-run", action="store_true", help="run: compute the calls, register nothing"
    )
    p.add_argument("--limit", type=int, default=20, help="show: rows")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(fn=cmd_forecast)

    p = sub.add_parser(
        "agents",
        help="model routing: list [--all] [--days N] | set-model <agent_key> <model_id|default>",
    )
    p.add_argument("action", choices=["list", "set-model"])
    p.add_argument("agent_key", nargs="?", help="set-model: agent key (see `agents list`)")
    p.add_argument(
        "model", nargs="?", help="set-model: model id, or 'default' to clear the DB override"
    )
    p.add_argument("--all", action="store_true", help="list: every agents row")
    p.add_argument("--days", type=int, default=30, help="list: runs/spend window (days)")
    p.set_defaults(fn=cmd_agents)

    p = sub.add_parser(
        "api",
        help="serve the FastAPI app with uvicorn on SOVA_API_HOST:SOVA_API_PORT "
        "(default 127.0.0.1:8000); `make api` adds --reload",
    )
    p.add_argument("--host", default="", help="override SOVA_API_HOST (default 127.0.0.1)")
    p.add_argument("--port", type=int, default=0, help="override SOVA_API_PORT (default 8000)")
    p.add_argument("--reload", action="store_true", help="uvicorn auto-reload (development)")
    p.set_defaults(fn=cmd_api)

    p = sub.add_parser(
        "gateway",
        help="API + built dashboard on http://127.0.0.1:8000 in this terminal (Ctrl-C stops); "
        "the compose worker runs the schedule (make worker-up)",
    )
    p.add_argument("--port", type=int, default=0, help="override SOVA_API_PORT (default 8000)")
    p.add_argument("--host", default="", help="override SOVA_API_HOST (default 127.0.0.1)")
    p.add_argument(
        "--no-dashboard", action="store_true", help="serve the API only (no static dashboard)"
    )
    p.add_argument(
        "--dev",
        action="store_true",
        help="dashboard dev mode: print how to run `pnpm dev` against this port instead of "
        "serving dashboard/dist",
    )
    p.add_argument(
        "--db-wait",
        type=int,
        default=None,
        help="seconds to wait for Postgres (default SOVA_WORKER_DB_WAIT_S)",
    )
    p.set_defaults(fn=cmd_gateway)

    p = sub.add_parser(
        "setup",
        help="first run, idempotent: tools, .env from .env.example, db up, alembic, seed, "
        "check-llm (non-fatal), dashboard build",
    )
    p.add_argument("--non-interactive", action="store_true", help="never prompt")
    p.add_argument("--skip-llm", action="store_true", help="skip the check-llm step")
    p.add_argument("--skip-dashboard", action="store_true", help="skip pnpm install/build")
    p.add_argument("--db-wait", type=int, default=120, help="seconds to wait for Postgres")
    p.set_defaults(fn=cmd_setup)

    p = sub.add_parser(
        "doctor",
        help="verify the install: tools, containers + port bindings, db + alembic head, .env "
        "keys, heartbeat, data/, disk, jobs, budget, strategies; exit 1 on any FAIL",
    )
    p.add_argument(
        "--llm", action="store_true", help="also make one tiny chat + embed call (a provider call)"
    )
    p.set_defaults(fn=cmd_doctor)

    p = sub.add_parser(
        "macro-event",
        help='on-demand macro-event SOP: run --event "..." [--symbols A,B] [--dry-run] | list',
    )
    p.add_argument("action", choices=["run", "list"])
    p.add_argument("--event", default="", help="run: what happened, in your words (trusted)")
    p.add_argument("--symbols", default="", help="run: comma list; default = the hedge universe")
    p.add_argument("--terms", default="", help="run: extra search terms for the stored events")
    p.add_argument("--since-hours", type=float, default=None, help="run: events window (36)")
    p.add_argument("--max-calls", type=int, default=None, help="run: at most N calls (4)")
    p.add_argument("--horizon", type=int, default=None, help="run: default horizon sessions (2)")
    p.add_argument("--dry-run", action="store_true", help="run: roll back DB writes, no file")
    p.add_argument(
        "--provider", default="", help="override SOVA_LLM_PROVIDER (bedrock|ollama|echo)"
    )
    p.set_defaults(fn=cmd_macro_event)

    p = sub.add_parser(
        "bars-audit", help="list close-to-close jumps that look like unadjusted splits"
    )
    p.add_argument("--days", type=int, default=150)
    p.add_argument("--threshold", type=float, default=0.35, help="fraction, 0.35 = 35%%")
    p.set_defaults(fn=cmd_bars_audit)

    p = sub.add_parser("splits", help="stock splits applied to bars and the ledger: sync | list")
    p.add_argument("action", choices=["sync", "list"])
    p.set_defaults(fn=cmd_splits)

    p = sub.add_parser(
        "themes",
        help="cross-event market themes: show | update | attention | duplicates | merge",
    )
    p.add_argument(
        "action",
        nargs="?",
        default="show",
        choices=["show", "update", "attention", "duplicates", "merge"],
    )
    p.add_argument("--keep", default=None, help="merge: the theme that stays (T-xxxxxxxx)")
    p.add_argument("--drop", default=None, help="merge: the theme retired into it")
    p.add_argument("--min-similarity", type=float, default=0.55, help="duplicates: floor")
    p.add_argument("--all", action="store_true", help="include dormant themes")
    p.add_argument("--limit", type=int, default=12)
    p.add_argument("--events", type=int, default=8, help="events listed per theme")
    p.add_argument("--provider", default=None)
    p.set_defaults(fn=cmd_themes)

    p = sub.add_parser(
        "calls", help="paper call follower: report | coverage | init (learning mode)"
    )
    p.add_argument("action", nargs="?", default="report", choices=["report", "coverage", "init"])
    p.add_argument("--since", default="", help="report: calls registered on/after YYYY-MM-DD")
    p.add_argument("--calls", action="store_true", help="report: list every call")
    p.add_argument("--days", type=int, default=30, help="coverage: look-back window")
    p.add_argument(
        "--target-pct", type=Decimal, default=Decimal("30"), help="init: owner base target"
    )
    p.set_defaults(fn=cmd_calls)

    p = sub.add_parser(
        "mcp",
        help="serve Sova's tools to an MCP client over stdio (read + propose; no listener)",
    )
    p.add_argument(
        "--allow-launch",
        action="store_true",
        help="also offer the launch tier (queue a research swarm for the worker)",
    )
    p.set_defaults(fn=cmd_mcp)

    _register_review(sub)  # P5 M5
    _register_m7(sub)  # P5 M7: users, service, gateway --no-db-start

    _strategy_commands(sub, sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(argv)
    return args.fn(args)


def _strategy_commands(sub, argv: list[str]) -> None:
    """The commands strategies bring (`commands:` in strategy.yaml). Each is listed in the
    help; the strategy's code is imported only for the one that is being run."""
    from sova.execution import manifest

    for m in manifest.manifests().values():
        for name, command in m.commands.items():
            if name in sub.choices:
                print(f"{m.key}: `sova {name}` is a command of Sova's own", file=sys.stderr)
                continue
            p = sub.add_parser(name, help=command.help)
            if argv[:1] == [name]:
                manifest.extension(m, command.run)(p)


def cmd_mcp(args: argparse.Namespace) -> int:
    """`sova mcp [--allow-launch]`: the tool registry as an MCP server on stdin / stdout
    (sova/tools/mcp_server.py). For an MCP client's config, e.g. Claude Code:
    `claude mcp add sova -- sova mcp`. It opens no socket; the caller is the owner; every
    call is audited as `mcp.tool_called`. Nothing is printed to stdout but the protocol."""
    from sova.tools import mcp_server

    return mcp_server.main(allow_launch=bool(args.allow_launch))


def cmd_review(args: argparse.Namespace) -> int:
    """`sova review weekly [--dry-run] [--since YYYY-MM-DD] [--estimate]`: the weekly
    self-improvement review now (sova/intelligence/review.py). It drafts staged skill
    versions and parameter / allocation proposals for Review; nothing it writes changes
    behaviour. `--dry-run` makes the same model call and writes nothing but its own run
    (so its cost is counted). `--estimate` prints the input size and the upper-bound cost
    and stops before any model call."""
    import json as _json

    from sova.intelligence import review
    from sova.intelligence.models import resolve_model

    settings = get_settings()
    since = None
    if args.since:
        since = datetime.fromisoformat(args.since).replace(tzinfo=UTC)
    if args.estimate:
        with session_scope() as session:
            inputs = review.gather(session, settings=settings, since=since)
            system, _ = review.system_text(session)
            user = review.render(inputs)
            model = resolve_model(session, review.AGENT_KEY, settings)
            session.rollback()
        est = review.estimate(
            len(system) + len(user), model, int(settings.review_max_tokens), settings
        )
        print(_json.dumps(est, indent=2))
        print(f"facts={len(inputs.facts)} skills={sorted(inputs.skills)}")
        print(f"params={sorted(inputs.params)}")
        for line in inputs.left_out:
            print(f"left out: {line}")
        return 0
    with session_scope() as session:
        run, output = review.record_manual_run(
            session, _llm_for(args), dry_run=bool(args.dry_run), since=since, settings=settings
        )
    est = output.get("estimate") or {}
    print(
        f"run {run.id} {run.status}{' (dry run: nothing written)' if args.dry_run else ''}; "
        f"model {output.get('_model') or est.get('model')}; "
        f"estimate <= ${est.get('with_retry_usd')}"
    )
    if output.get("error"):
        print(f"error: {output['error']}")
        return 1
    if output.get("skipped"):
        print(f"skipped: {output['skipped']}")
        return 0
    print(f"summary (model-written): {output.get('summary', '')}")
    key = "would_propose" if args.dry_run else "proposed"
    print(
        _json.dumps({key: output.get(key), "refused": output.get("refused")}, indent=2, default=str)
    )
    return 0


def _register_review(sub) -> None:
    p = sub.add_parser(
        "review", help="weekly self-improvement review: drafts for Review, nothing changes"
    )
    p.add_argument("action", choices=["weekly"])
    p.add_argument("--dry-run", action="store_true", help="the model call, nothing written")
    p.add_argument("--since", default="", help="the 'week' starts here (YYYY-MM-DD)")
    p.add_argument("--estimate", action="store_true", help="print the cost estimate and stop")
    p.add_argument("--provider", default="", help="override SOVA_LLM_PROVIDER")
    p.set_defaults(fn=cmd_review)


# ------------------------------------------------------------------ P5 M7: users, service
def _user_by(session, who: str):
    """A user by id or by email (case-insensitive); None when there is none."""
    import uuid as _uuid

    from sqlalchemy import func, select

    from sova.models import User

    try:
        return session.get(User, _uuid.UUID(who))
    except ValueError:
        return session.execute(
            select(User).where(func.lower(User.email) == who.strip().lower())
        ).scalar_one_or_none()


def _csv(value: str | None) -> list[str] | None:
    """`a,b` -> [a, b]; `none` or an empty string -> []; not given -> None."""
    if value is None:
        return None
    if value.strip().lower() in ("", "none"):
        return []
    return [x.strip() for x in value.split(",") if x.strip()]


def _print_users(rows) -> None:
    width = max([len(u.email) for u in rows] + [len("email")])
    print(
        f"{'email':<{width}}  {'name':<20} {'role':<8} {'active':<6} {'plan':<8} "
        f"{'amounts':<8} sections / report kinds"
    )
    for u in rows:
        a = u.access
        print(
            f"{u.email:<{width}}  {u.display_name[:20]:<20} {u.role:<8} "
            f"{'yes' if u.is_active else 'no':<6} {a.plan_key:<8} "
            f"{'hidden' if a.hide_amounts else 'shown':<8} "
            f"{', '.join(a.sections) or '-'} / {', '.join(a.report_kinds) or '-'}"
        )
        if a.overrides:
            print(f"{'':<{width}}  overrides: {a.overrides}")
        print(f"{'':<{width}}  id {u.id}")


def cmd_users(args: argparse.Namespace) -> int:
    """`sova users list | add | access` (P5 M7): the people who may see the dashboard and
    what each sees. The same service functions as `GET /users`, `POST /users` and
    `PATCH /users/{id}/access` (sova/api/v1/users.py), with the owner as the actor, so the
    validation and the audit rows (`user.created`, `user.access_changed`) are the same.
    `add` and `access` need `--reason`. A user row gives nobody a way in: there is no
    login before P6 and the API stays on loopback.

    add     --email E --name N [--plan family] --reason R
    access  <email or id> [--sections a,b|none] [--add-sections a,b] [--remove-sections a,b]
            [--report-kinds a,b|none] [--hide-amounts on|off] [--plan KEY]
            [--set chat.enabled=true ...] [--clear-overrides] --reason R
    """
    import json as _json

    from fastapi import HTTPException
    from pydantic import ValidationError

    from sova.api.v1 import access as v1_access
    from sova.api.v1 import users
    from sova.api.v1.schemas import AccessPatch, UserCreate

    try:
        with session_scope() as session:
            if args.action == "list":
                _print_users(users.list_users(session))
                return 0
            owner = v1_access.resolve(session, None)
            if args.action == "add":
                if not args.email or not args.name:
                    print("usage: sova users add --email E --name N [--plan family] --reason R")
                    return 2
                result = users.create_user(
                    session,
                    owner,
                    UserCreate(
                        email=args.email,
                        display_name=args.name,
                        plan_key=args.plan or "family",
                        reason=args.reason or "",
                    ),
                )
                session.flush()
                print(
                    f"added {args.email.strip().lower()} (id {result.detail}, plan "
                    f"{args.plan or 'family'}): no sections yet, amounts hidden; audit row "
                    f"{result.audit_id}"
                )
                print(f"next: sova users access {result.detail} --sections ... --reason ...")
                return 0
            target = _user_by(session, args.who or "")
            if target is None:
                print(f"error: no user '{args.who}' (sova users list)")
                return 2
            current = session.get(users.UserAccess, target.id)
            sections = _csv(args.sections)
            if args.add_sections or args.remove_sections:
                have = list(current.sections) if current is not None else []
                base = sections if sections is not None else have
                wanted = [*base, *(_csv(args.add_sections) or [])]
                drop = set(_csv(args.remove_sections) or [])
                sections = [x for x in dict.fromkeys(wanted) if x not in drop]
            overrides = None
            if args.clear_overrides:
                overrides = {}
            if args.set:
                merged = (
                    {}
                    if args.clear_overrides or current is None
                    else {k: dict(v) for k, v in (current.overrides or {}).items()}
                )
                for item in args.set:
                    path, sep, raw = item.partition("=")
                    capability, dot, key = path.partition(".")
                    if not sep or not dot or not key:
                        print(f"error: --set takes capability.key=value, got '{item}'")
                        return 2
                    try:
                        value = _json.loads(raw)
                    except ValueError:
                        value = raw
                    merged.setdefault(capability, {})[key] = value
                overrides = merged
            hide = {"on": True, "off": False}.get(args.hide_amounts) if args.hide_amounts else None
            changes = {
                "sections": sections,
                "report_kinds": _csv(args.report_kinds),
                "hide_amounts": hide,
                "plan_key": args.plan,
                "overrides": overrides,
            }
            if all(v is None for v in changes.values()):
                print(
                    "nothing to change: give at least one of --sections, --add-sections, "
                    "--remove-sections, --report-kinds, --hide-amounts, --plan, --set, "
                    "--clear-overrides"
                )
                return 2
            result = users.update_access(
                session, owner, str(target.id), AccessPatch(**changes, reason=args.reason or "")
            )
            session.flush()
            shown = next(u for u in users.list_users(session) if u.id == str(target.id))
            _print_users([shown])
            print(f"audit row {result.audit_id}")
            return 0
    except HTTPException as exc:
        print(f"error: {exc.detail}")
        return 2
    except ValidationError as exc:
        for err in exc.errors():
            where = ".".join(str(x) for x in err["loc"])
            hint = " (give --reason, 3 to 500 characters)" if where == "reason" else ""
            print(f"error: {where}: {err['msg']}{hint}")
        return 2


def cmd_service(args: argparse.Namespace) -> int:
    """`sova service install | remove | status | pause | resume [--dry-run]` (P5 M7,
    sova/ops/service.py): a cron watchdog (`@reboot` and every 5 minutes,
    scripts/gateway-watchdog.sh) that keeps `sova gateway` running on 127.0.0.1. `pause`
    creates data/gateway.paused, which the watchdog honours; `--dry-run` prints the
    crontab `install` / `remove` would write and changes nothing."""
    from sova.ops import service

    if args.action == "install":
        return service.install(dry_run=bool(args.dry_run))
    if args.action == "remove":
        return service.remove(dry_run=bool(args.dry_run))
    if args.action == "pause":
        return service.pause()
    if args.action == "resume":
        return service.resume()
    return service.status()


def _register_m7(sub) -> None:
    p = sub.add_parser(
        "users", help="who may see the dashboard and what: list | add | access (audited)"
    )
    p.add_argument("action", choices=["list", "add", "access"])
    p.add_argument("who", nargs="?", default=None, help="access: the user's email or id")
    p.add_argument("--email", default=None, help="add: the person's email")
    p.add_argument("--name", default=None, help="add: the display name")
    p.add_argument("--plan", default=None, help="add / access: plan key (default family)")
    p.add_argument("--sections", default=None, help="access: exactly these (a,b or none)")
    p.add_argument("--add-sections", default=None, help="access: switch these on")
    p.add_argument("--remove-sections", default=None, help="access: switch these off")
    p.add_argument("--report-kinds", default=None, help="access: exactly these (a,b or none)")
    p.add_argument("--hide-amounts", choices=["on", "off"], default=None)
    p.add_argument(
        "--set",
        action="append",
        default=[],
        metavar="CAPABILITY.KEY=VALUE",
        help="access: one plan override, e.g. chat.enabled=true (repeatable)",
    )
    p.add_argument("--clear-overrides", action="store_true", help="access: drop every override")
    p.add_argument("--reason", default=None, help="add / access: why (required, audited)")
    p.set_defaults(fn=cmd_users)

    p = sub.add_parser(
        "service",
        help="cron watchdog that keeps `sova gateway` running on 127.0.0.1: "
        "install | remove | status | pause | resume",
    )
    p.add_argument("action", choices=["install", "remove", "status", "pause", "resume"])
    p.add_argument(
        "--dry-run", action="store_true", help="install / remove: print the crontab, write nothing"
    )
    p.set_defaults(fn=cmd_service)

    # `sova gateway --no-db-start`: added to the existing parser, registered above.
    gateway = sub.choices.get("gateway")
    if gateway is not None:
        gateway.add_argument(
            "--no-db-start",
            action="store_true",
            help="do not start the compose `db` container when the database is down",
        )


if __name__ == "__main__":
    sys.exit(main())
