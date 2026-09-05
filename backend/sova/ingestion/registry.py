"""Builds the configured MarketDataSource chain and NewsSource list from
settings. Adapter modules are optional at import time so partial builds still
run; each module exposes `build(settings)` (market data, returns a source or
None when unconfigured) or `build_all(settings, session=None)` (news, returns a
list)."""

from __future__ import annotations

import importlib
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.config import Settings
from sova.ingestion.marketdata.chain import FallbackMarketData
from sova.ingestion.marketdata.yfinance_source import YFinanceSource
from sova.ingestion.news.rss_source import RSSSource
from sova.models import Source
from sova.providers.base import MarketDataSource, NewsSource

log = logging.getLogger(__name__)

# Order matters: primaries first per docs/research/phase1-source-list.md.
MARKET_DATA_MODULES = [
    "sova.ingestion.marketdata.alpaca_source",  # US equities realtime IEX
    "sova.ingestion.marketdata.twelvedata_source",  # forex + crypto realtime
    "sova.ingestion.marketdata.tiingo_source",  # US EOD 30y
    "sova.ingestion.marketdata.massive_source",  # US EOD (5/min)
    "sova.ingestion.marketdata.fred_source",  # macro series as 1d bars
    "sova.ingestion.marketdata.eia_source",  # energy series as 1d bars
    "sova.ingestion.marketdata.public_source",  # stub: explains why not wired (P3)
]

NEWS_MODULES = [
    "sova.ingestion.news.gdelt_source",
    "sova.ingestion.news.edgar_source",
    "sova.ingestion.news.congress_source",
    "sova.ingestion.news.tiingo_news",
    "sova.ingestion.news.marketaux_source",
    "sova.ingestion.news.alphavantage_news",
    "sova.ingestion.news.massive_news",
    "sova.ingestion.news.yfinance_news",
]


def _import(module: str):
    try:
        return importlib.import_module(module)
    except ImportError as exc:
        log.debug("adapter %s not available: %s", module, exc)
        return None


def build_market_data(settings: Settings) -> FallbackMarketData:
    sources: list[MarketDataSource] = []
    for module_name in MARKET_DATA_MODULES:
        module = _import(module_name)
        if module is None:
            continue
        try:
            source = module.build(settings)
        except Exception as exc:  # misconfiguration must never take down the chain
            log.warning("could not build %s: %s", module_name, exc)
            continue
        if source is not None:
            sources.append(source)
    fallback = YFinanceSource(proxies=settings.proxy_list)
    return FallbackMarketData(sources, fallback)


def build_news_sources(settings: Settings, session: Session | None = None) -> list[NewsSource]:
    sources: list[NewsSource] = []
    if session is not None:
        rss_rows = (
            session.execute(select(Source).where(Source.kind == "rss", Source.is_active.is_(True)))
            .scalars()
            .all()
        )
        sources.extend(RSSSource(row.name, row.url) for row in rss_rows if row.url)
    for module_name in NEWS_MODULES:
        module = _import(module_name)
        if module is None:
            continue
        try:
            sources.extend(module.build_all(settings, session))
        except Exception as exc:
            log.warning("could not build %s: %s", module_name, exc)
    return sources
