"""Sova command line: `uv run sova <command>`.

check-sources   probe every configured data/news source and report status
seed            load the domain seed pack (sources, instruments, entities, skills)
ingest          pull news from all (or one) configured source(s) into the graph
bars            fetch bars for a symbol through the fallback chain and store them
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import UTC, datetime, timedelta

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
    from sova.providers.llm import get_llm_provider

    settings = get_settings()
    print(f"provider={settings.llm_provider} region={settings.aws_region}")
    try:
        llm = get_llm_provider(settings)
        resp = llm.chat([{"role": "user", "content": "Reply with the single word: ready"}])
        preview = resp.text.strip()[:60]
        print(f"chat  OK   model={resp.model} tokens_in={resp.tokens_in} -> {preview!r}")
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
        return 1


def cmd_skills(args: argparse.Namespace) -> int:
    """List skills/versions or promote a version to active (owner action)."""
    from datetime import UTC, datetime

    from sqlalchemy import select

    from sova.models import Skill, SkillVersion
    from sova.services import audit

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
        for v in versions:
            if v.status == "active" and v.id != target.id:
                v.status = "retired"
        target.status, target.promoted_at = "active", datetime.now(UTC)
        target.evaluation = {**target.evaluation, "promoted_by": "owner", "via": "cli"}
        audit.record(
            session,
            actor_kind="user",
            actor_id="owner",
            action="skill.promoted",
            object_type="skill_version",
            object_id=str(target.id),
        )
        print(f"promoted {args.key} v{args.version} -> active")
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
        rep = triage_pending(session, _llm_for(args), limit=args.limit)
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
        rep = consume_swarms(session, _llm_for(args), max_swarms=args.max)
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
        report = run_seed(session)
    print(
        f"sources={report.sources} instruments={report.instruments} entities={report.entities} "
        f"skills+={report.skills_created} versions+={report.skill_versions_created} "
        f"unchanged={report.skill_versions_unchanged}"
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

    args = parser.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
