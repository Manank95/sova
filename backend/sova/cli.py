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
