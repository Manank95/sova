"""Scheduled ingestion + intelligence jobs. Every run is recorded as an agent_runs row
under a per-job agent so the dashboard can show freshness and failures.

Cadence is configuration: every cron string is a `SOVA_CRON_*` Settings field
(config.py; rationale and the cost arithmetic in docs/operations.md). Defaults, UTC:
- `ingest.news`  every 2 h at :00 (news strategies are latency-tolerant by design).
- `intelligence.pass`  02:05 / 11:05 / 22:05 (`cron_triage`) - ONE sequential job:
                 prescore (decision model on fresh untriaged events) -> embed (<= `embed_limit`
                 events, duplicates collapsed) -> triage (<= `triage_limit` highest-ranked
                 events) -> themes (storylines, theme map, analyses) -> research swarms
                 (<= `swarm_max_per_run`, highest priority first, items older than
                 `swarm_max_age_h` expire; lessons/0019, 0021) -> decision shadow. Each step
                 records its own agent run and a failing step does not stop the next.

Every LLM-calling job (`triage`, `swarm`; `etf.brief` in intraday_jobs; a strategy's own) calls
`sova.intelligence.cost.budget_guard` first and records `{"skipped": ...}` instead of spending
when the daily budget is exhausted. Call it at the top of any new LLM job. A job whose model
step failed after it wrote its report raises `JobFailed(output=...)` so the run is recorded
`failed` with its writes kept (a plain exception also marks the run failed).

Bars (UTC):
- `bars.us`          21:15 weekdays — 1d bars for USD equities/ETFs/indices/futures.
- `bars.in`          10:15 weekdays — 1d bars for INR equities/indices.
- `bars.24x7`        every 4h at :05 — 1h bars for crypto + forex (3 days).
- `bars.24x7.daily`  00:10 daily — 1d bars for crypto + forex (7 days). Paper strategies
  read `ctx.bars(sym, n, "1d")` and the risk engine's `stale_data` check (30h) blocks
  buys AND closes when the latest 1d bar is old; the 1h job never refreshes 1d bars,
  so without this job crypto 1d data would go stale in paper.
"""

from __future__ import annotations

import logging
import time
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError

from sova.config import Settings, get_settings
from sova.db import session_scope
from sova.models import Agent, AgentRun, Instrument
from sova.providers.base import SchedulerPort
from sova.services import audit

log = logging.getLogger("sova.jobs")


def _ensure_agent(session, key: str, name: str) -> Agent:
    agent = session.execute(select(Agent).where(Agent.key == key)).scalar_one_or_none()
    if agent is None:
        agent = Agent(key=key, name=name, kind="ingest", config={})
        session.add(agent)
        session.flush()
    return agent


class _RetryJob(Exception):
    """Raised inside the job transaction to roll it back and run the job once more."""


class JobFailed(RuntimeError):
    """Raise from a job body when its work ended in failure but its writes must be KEPT
    (a model call failed after the report, the audit and the per-strategy agent runs
    were written): `_record_run` marks the agent run `failed`, stores `output` as the
    run output and commits. A plain exception does the same minus the output."""

    def __init__(self, message: str, output: dict | None = None):
        super().__init__(message)
        self.output = output or {}


def is_deadlock(exc: BaseException) -> bool:
    """psycopg surfaces Postgres deadlocks as OperationalError(DeadlockDetected)."""
    orig = getattr(exc, "orig", exc)
    return type(orig).__name__ == "DeadlockDetected" or "deadlock detected" in str(exc).lower()


DEADLOCK_RETRY_DELAY_S = 3.0


def _record_run(agent_key: str, agent_name: str, fn, _sleep=time.sleep) -> None:
    """Run `fn(session)` inside a transaction and persist an agent_runs row. A deadlock
    (concurrent jobs/CLIs touching the same rows — seen live 2026-10-11 between triage and
    a concurrent writer) rolls the attempt back and retries once after a short pause."""
    for attempt in range(2):
        try:
            _record_run_once(agent_key, agent_name, fn, attempt)
            return
        except _RetryJob:
            log.warning("job %s hit a deadlock; retrying once", agent_key)
            _sleep(DEADLOCK_RETRY_DELAY_S)
        except OperationalError as exc:
            # The run row itself could not be written (connection refused, db restarting):
            # one line, no traceback, and the scheduler keeps running - the next fire of this
            # job tries again. Deadlocks are handled above; everything else is a job failure
            # already recorded by _record_run_once.
            log.error(
                "job %s skipped: database unreachable (%s: %s)",
                agent_key,
                type(exc).__name__,
                str(exc).splitlines()[0][:200] if str(exc) else "",
            )
            return


def _record_run_once(agent_key: str, agent_name: str, fn, attempt: int) -> None:
    started = datetime.now(UTC)
    with session_scope() as session:
        agent = _ensure_agent(session, agent_key, agent_name)
        run = AgentRun(agent_id=agent.id, trigger="schedule", status="running")
        session.add(run)
        session.flush()
        try:
            output = fn(session) or {}
            run.status, run.output = "succeeded", output
        except JobFailed as exc:  # the job's writes stand; only the verdict is 'failed'
            log.error("job %s failed: %s", agent_key, exc)
            run.status, run.error = "failed", f"{type(exc).__name__}: {exc}"
            run.output = exc.output
        except Exception as exc:
            if attempt == 0 and is_deadlock(exc):
                raise _RetryJob from exc  # session_scope rolls everything back
            log.exception("job %s failed", agent_key)
            run.status, run.error = "failed", f"{type(exc).__name__}: {exc}"
        run.finished_at = datetime.now(UTC)
        audit.record(
            session,
            actor_kind="system",
            actor_id=agent_key,
            action=f"job.{run.status}",
            object_type="agent_run",
            object_id=str(run.id),
            context={"seconds": (run.finished_at - started).total_seconds()},
        )


def job_ingest_news() -> None:
    from sova.ingestion.news.service import ingest_source_safe
    from sova.ingestion.registry import build_news_sources

    def run(session):
        settings = get_settings()
        since = datetime.now(UTC) - timedelta(days=2)
        summary = {}
        for source in build_news_sources(settings, session):
            if not source.is_configured():
                continue
            summary[source.name] = ingest_source_safe(
                session, source, since=since, limit=100
            ).as_dict()
            # Commit per source: the next source's network fetch (up to minutes for the
            # EDGAR page walk) must not run inside a transaction holding this one's
            # writes (lessons/0013). A retry re-reads committed sources harmlessly: they
            # dedupe by content hash and stored identity.
            session.commit()
        return summary

    _record_run("ingest.news", "News ingestion", run)


def job_ingest_bars(
    asset_classes: tuple[str, ...],
    timeframe: str = "1d",
    days: int = 7,
    currencies: tuple[str, ...] | None = None,
    agent_key: str | None = None,
) -> None:
    """Fetch `timeframe` bars for the last `days` days for every active instrument in
    `asset_classes` (optionally narrowed to `currencies`). Runs are recorded under
    `agent_key` (default `ingest.bars.<classes>`, the 1d convention)."""
    from sova.execution import corporate_actions
    from sova.ingestion.marketdata.service import upsert_bars
    from sova.ingestion.registry import build_market_data

    def run(session):
        settings = get_settings()
        chain = build_market_data(settings)
        end = datetime.now(UTC)
        start = end - timedelta(days=days)
        stmt = select(Instrument).where(
            Instrument.is_active.is_(True), Instrument.asset_class.in_(asset_classes)
        )
        if currencies:  # market-session jobs must not refetch other markets
            stmt = stmt.where(Instrument.currency.in_(currencies))
        instruments = session.execute(stmt).scalars().all()
        summary = {}
        for inst in instruments:
            try:
                bars = chain.get_bars(
                    inst.symbol, timeframe, start, end, asset_class=inst.asset_class
                )
                summary[inst.symbol] = {
                    "bars": upsert_bars(session, inst, timeframe, bars, chain.last_source or "?"),
                    "source": chain.last_source,
                }
            except Exception as exc:
                summary[inst.symbol] = {"error": f"{type(exc).__name__}: {exc}"}
        if timeframe == "1d" and set(asset_classes) & set(corporate_actions.SPLIT_CLASSES):
            # A refresh on or after an ex-date brings split-adjusted bars: put the older
            # bars and the ledger on the same basis before any strategy reads them.
            session.flush()
            try:
                with session.begin_nested():
                    summary["_splits"] = corporate_actions.sync(session, chain=chain)
            except Exception as exc:
                log.exception("split sync after bar refresh failed")
                summary["_splits"] = {"error": f"{type(exc).__name__}: {exc}"}
        return summary

    key = agent_key or f"ingest.bars.{'_'.join(asset_classes)}"
    _record_run(key, f"Bars {','.join(asset_classes)} {timeframe}", run)


def job_corporate_actions() -> None:
    """Find splits for held / on-order / gapped equities and ETFs and apply each once to the
    stored bars and the paper ledger (sova/execution/corporate_actions.py)."""
    from sova.execution import corporate_actions
    from sova.ingestion.registry import build_market_data

    def run(session):
        return corporate_actions.sync(session, chain=build_market_data(get_settings()))

    _record_run("corporate.actions", "Corporate actions (splits)", run)


def register_ingestion_jobs(scheduler: SchedulerPort, settings: Settings | None = None) -> None:
    s = settings or get_settings()
    # News/OSINT: every 2 h by default (latency-tolerant by design; SOVA_CRON_NEWS_INGEST).
    scheduler.add_cron_job("ingest.news", s.cron_news_ingest, job_ingest_news)
    # US session close (16:00 ET) -> 21:15 UTC covers both DST states with a margin.
    scheduler.add_cron_job(
        "bars.us",
        s.cron_bars_us,
        lambda: job_ingest_bars(("equity", "etf", "index", "future"), currencies=("USD",)),
    )
    # India close (15:30 IST = 10:00 UTC).
    scheduler.add_cron_job(
        "bars.in",
        s.cron_bars_in,
        lambda: job_ingest_bars(("equity", "index"), currencies=("INR",)),
    )
    scheduler.add_cron_job("corporate.actions", s.cron_corporate_actions, job_corporate_actions)
    # Crypto + forex: 1h bars every 4 hours ...
    scheduler.add_cron_job(
        "bars.24x7",
        s.cron_bars_24x7,
        lambda: job_ingest_bars(("crypto", "forex"), timeframe="1h", days=3),
    )
    # ... and 1d bars once a day after the UTC day rolls (vendors stamp the daily bar
    # at 00:00 UTC), so `ctx.bars(sym, n, "1d")` and the 30h stale-data check stay
    # fresh for the 24/7 paper strategies (crypto_momentum).
    scheduler.add_cron_job(
        "bars.24x7.daily",
        s.cron_bars_24x7_daily,
        lambda: job_ingest_bars(
            ("crypto", "forex"), timeframe="1d", days=7, agent_key="ingest.bars.crypto_forex.1d"
        ),
    )


# ----------------------------------------------------------------- intelligence
def _llm():
    from sova.providers.llm import get_llm_provider

    return get_llm_provider(get_settings())


BUDGET_SKIP = "llm daily budget exceeded (llm.budget_exceeded audited; see `sova cost today`)"


def job_triage(limit: int | None = None) -> None:
    """LLM triage of up to `limit` (default `triage_limit`, 150) untriaged events; skipped
    (recorded, not failed) when the daily LLM budget is exhausted."""
    from sova.intelligence.cost import budget_guard
    from sova.intelligence.triage import triage_pending

    def run(session):
        settings = get_settings()
        if not budget_guard(session, "triage"):
            return {"skipped": BUDGET_SKIP}
        rep = triage_pending(
            session,
            _llm(),
            limit=limit or settings.triage_limit,
            window_h=settings.triage_window_h,
            min_prescore=settings.triage_min_prescore,
            swarm_min_relevance=settings.swarm_min_relevance,
        )
        return dict(rep.__dict__)

    _record_run("triage.job", "Triage job", run)


def job_embed(limit: int | None = None) -> None:
    """Embeddings are ~$0.02/M tokens (well under a cent per pass): not budget-guarded.
    The limit (default `embed_limit`, 2000) covers a pass's fresh events; it runs BEFORE triage."""
    from sova.intelligence.embeddings import process_new_events

    def run(session):
        settings = get_settings()
        return process_new_events(
            session, _llm(), limit=limit or settings.embed_limit, commit_each=True
        ).__dict__

    _record_run("embeddings.job", "Embeddings job", run)


def storyline_twin(session, event, window_h: float, max_distance: float):
    """(event_id, distance) of the nearest event a swarm already researched in the last
    `window_h` hours, when it is within `max_distance` (cosine) of `event` - the same story
    from another outlet. None when the event has no embedding or nothing is that close.
    Triage has no novelty input, so five outlets on one story opened five swarms; the
    embedding decides it deterministically here (lessons/0021)."""
    from sova.models import AgentMessage, Event

    if event is None or event.embedding is None or window_h <= 0 or max_distance <= 0:
        return None
    since = datetime.now(UTC) - timedelta(hours=float(window_h))
    ids = set()
    for m in session.execute(
        select(AgentMessage).where(
            AgentMessage.topic == "research.completed", AgentMessage.created_at >= since
        )
    ).scalars():
        body = m.body or {}
        if body.get("mode", "live") != "live":
            continue  # a retrodiction replay is not research on today's storyline
        try:
            eid = uuid.UUID(str(body.get("event_id")))
        except (ValueError, TypeError):
            continue
        if eid != event.id:
            ids.add(eid)
    if not ids:
        return None
    dist = Event.embedding.cosine_distance(event.embedding).label("dist")
    row = session.execute(
        select(Event.id, dist)
        .where(Event.id.in_(ids), Event.embedding.is_not(None))
        .order_by(dist)
        .limit(1)
    ).first()
    if row is None or row.dist is None or float(row.dist) > max_distance:
        return None
    return str(row.id), round(float(row.dist), 3)


def theme_kwargs(s: Settings) -> dict:
    """`update_themes` arguments from Settings (shared with `sova themes update`)."""
    return {
        "window_h": s.themes_window_h,
        "min_importance": s.themes_min_importance,
        "storyline_distance": s.themes_storyline_distance,
        "max_analyses": s.themes_max_analyses,
        "max_calls": s.themes_max_calls,
        "dormant_days": s.themes_dormant_days,
        "dormant_days_small": s.themes_dormant_days_small or None,
        "merge_similarity": s.themes_merge_similarity,
        "watch_days": s.themes_watch_days,
        "watch_min_similarity": s.themes_watch_min_similarity,
        "watch_min_similarity_overlap": s.themes_watch_min_similarity_overlap,
        "watch_boost": s.themes_watch_boost,
    }


def theme_attention_step(s: Settings) -> dict:
    """GDELT DOC 2.0 attention for the active themes (intelligence/theme_attention.py).
    Runs BEFORE the theme transaction opens and manages its own short sessions: the HTTP
    calls (>= 6 s apart) happen with no transaction open (lessons/0013). Never raises -
    GDELT being throttled or down must not cost the pass its theme update."""
    if not s.themes_attention_enabled:
        return {"skipped": "disabled (SOVA_THEMES_ATTENTION_ENABLED=0)"}
    try:
        from sova.intelligence.theme_attention import run_attention_pass

        return run_attention_pass(
            max_themes=s.themes_attention_max_themes,
            timespan=s.themes_attention_timespan,
            tries=s.themes_attention_tries,
            min_interval_s=s.themes_attention_interval_s,
            max_seconds=3000.0,
            max_failures_in_a_row=None,  # one unlucky theme must not end a patient run
        ).as_dict()
    except Exception as exc:  # noqa: BLE001 - belt and braces around a context-only step
        log.exception("theme attention step failed")
        return {"error": f"{type(exc).__name__}: {exc}"[:300]}


def job_theme_attention() -> None:
    """GDELT coverage and tone for the largest active themes (`themes.attention`). Its own
    job since 2026-12-05: at 30 s between calls and up to three tries it takes minutes, and
    the intelligence pass must not wait behind it. The HTTP phase holds no transaction."""
    s = get_settings()
    out = (
        theme_attention_step(s)
        if s.themes_enabled
        else {"skipped": "theme layer disabled (SOVA_THEMES_ENABLED=0)"}
    )
    _record_run("themes.attention", "Theme attention (GDELT)", lambda session: out)


def job_themes() -> None:
    """Theme layer (intelligence/themes.py): watch-list matching (code only) -> storylines
    -> theme map -> theme analyses with history. At most 1 + `themes_max_analyses` model
    calls per pass; budget-guarded. The GDELT attention readings the analyses quote come
    from the separate `themes.attention` job."""
    from sova.intelligence.cost import budget_guard
    from sova.intelligence.themes import update_themes

    s = get_settings()

    def run(session):
        if not s.themes_enabled:
            return {"skipped": "theme layer disabled (SOVA_THEMES_ENABLED=0)"}
        if not budget_guard(session, "themes"):
            return {"skipped": BUDGET_SKIP}
        rep = update_themes(session, _llm(), **theme_kwargs(s))
        if rep.failed:  # the map call failed: a green run would hide a dead theme layer
            raise JobFailed("theme map call failed: " + "; ".join(rep.errors)[:300], rep.as_dict())
        return rep.as_dict()

    _record_run("themes.job", "Theme layer job", run)


def consume_swarms(
    session,
    llm,
    max_swarms: int = 3,
    swarm_fn=None,
    max_age_h: float | None = None,
    storyline_window_h: float = 0.0,
    storyline_distance: float = 0.0,
) -> dict:
    """Claim `event.triaged` messages (highest priority first) and run one swarm per
    message, each inside a SAVEPOINT so a failing swarm (Python or DB error) cannot poison
    the batch. Messages queued longer than `max_age_h` expire first (stale news is not
    worth a swarm); the count is reported as `expired`. A message whose event repeats a
    storyline researched in the last `storyline_window_h` hours is consumed without a
    swarm (reported under `skipped_storyline`) and the next message takes its slot."""
    from sova.intelligence.agents import expire_messages, take_messages
    from sova.models import Event

    if swarm_fn is None:
        from sova.intelligence.swarm import run_swarm as swarm_fn
    expired = 0
    if max_age_h is not None and max_age_h > 0:
        expired = expire_messages(session, "event.triaged", timedelta(hours=float(max_age_h)))
    results, skipped = [], []
    ran = 0
    while ran < max_swarms and len(skipped) < max_swarms * 10:
        claimed = take_messages(session, "event.triaged", limit=1, prioritize=True)
        if not claimed:
            break
        msg = claimed[0]
        event_id = msg.body.get("event_id")
        twin = None
        if storyline_window_h > 0 and storyline_distance > 0:
            try:
                event = session.get(Event, uuid.UUID(str(event_id)))
            except (ValueError, TypeError):
                event = None
            twin = storyline_twin(session, event, storyline_window_h, storyline_distance)
        if twin is not None:
            msg.body = {**(msg.body or {}), "skipped_storyline": twin[0], "distance": twin[1]}
            skipped.append({"event_id": event_id, "same_story_as": twin[0], "distance": twin[1]})
            continue
        ran += 1
        try:
            with session.begin_nested():
                res = swarm_fn(session, llm, event_id)
            results.append(
                {
                    "event_id": event_id,
                    "predictions": [str(p) for p in res.registered_prediction_ids],
                    "rejected": len(res.rejected),
                }
            )
        except Exception as exc:  # savepoint rolled back; message stays processed
            log.exception("swarm failed for %s", event_id)
            results.append({"event_id": event_id, "error": f"{type(exc).__name__}: {exc}"[:300]})
    return {
        "swarms": results,
        "failed": sum(1 for r in results if "error" in r),
        "expired": expired,
        "skipped_storyline": skipped,
    }


def pending_swarm_messages(session) -> int:
    """Unclaimed `event.triaged` messages: the research backlog. Items older than
    `swarm_max_age_h` expire at the next pass, so a growing number here means
    `swarm_max_per_run` is below the inflow of fresh high-importance events."""
    from sova.models import AgentMessage

    return int(
        session.execute(
            select(func.count(AgentMessage.id)).where(
                AgentMessage.topic == "event.triaged", AgentMessage.processed_at.is_(None)
            )
        ).scalar_one()
    )


def job_swarm_consumer(max_swarms: int | None = None) -> None:
    """Consume `event.triaged` messages and run research swarms (LLM-heavy): at most
    `swarm_max_per_run` per run (or `max_swarms` if smaller), highest importance first,
    stale items expired; skipped when the daily LLM budget is exhausted. The USD budget
    (`budget_guard`) is the only spend cap - the former per-day swarm count was a second
    cap on the same thing (S2)."""
    from sova.intelligence.cost import budget_guard

    def run(session):
        settings = get_settings()
        if not budget_guard(session, "swarm"):
            return {"swarms": [], "failed": 0, "skipped": BUDGET_SKIP}
        allowed = int(settings.swarm_max_per_run)
        if max_swarms is not None:
            allowed = min(allowed, max(0, int(max_swarms)))
        if allowed <= 0:
            return {"swarms": [], "failed": 0, "skipped": "swarm_max_per_run is 0"}
        out = consume_swarms(
            session,
            _llm(),
            max_swarms=allowed,
            max_age_h=settings.swarm_max_age_h,
            storyline_window_h=settings.swarm_storyline_window_h,
            storyline_distance=settings.swarm_storyline_distance,
        )
        out["pending"] = pending_swarm_messages(session)
        return out

    _record_run("swarm.consumer", "Research swarm consumer", run)


def job_score() -> None:
    from sova.ingestion.registry import build_market_data
    from sova.intelligence.scorer import score_matured

    def run(session):
        chain = build_market_data(get_settings())
        rep = score_matured(session, chain)
        return {k: v for k, v in rep.__dict__.items() if k != "details"}

    _record_run("scorer.job", "Retrospection scorer", run)


INTELLIGENCE_STEPS = ("prescore", "embed", "triage", "themes", "swarm", "decision_shadow")


def job_intelligence_pass() -> None:
    """One sequential LLM pass: triage -> embed -> research swarms -> decision shadow.
    Every step is its own recorded run (`triage.job`, `embeddings.job`, `swarm.consumer`,
    `decision.shadow.job`) with its own transaction and budget check; a step that raises
    is logged and the next one still runs. Sequential by construction, so the four jobs
    can never overlap on the events table (lessons/0013) and there is one cron string
    (`SOVA_CRON_TRIAGE`) instead of four minute offsets."""
    steps = (
        ("prescore", job_prescore),
        # embed BEFORE triage (2026-11-21): duplicates collapse first, so triage's slots go
        # to distinct stories, and the theme layer has embeddings for everything it reads
        ("embed", job_embed),
        ("triage", job_triage),
        ("themes", job_themes),
        ("swarm", job_swarm_consumer),
        ("decision_shadow", job_decision_shadow),
    )
    for name, step in steps:
        try:
            step()
        except Exception:  # _record_run already recorded the failed run; keep going
            log.exception("intelligence pass: step %s raised; continuing", name)


def register_intelligence_jobs(scheduler: SchedulerPort, settings: Settings | None = None) -> None:
    """Three LLM passes a day by default (`SOVA_CRON_TRIAGE`: 02:05 / 11:05 / 22:05 UTC),
    each one sequential job; the old twice-an-hour rhythm is one .env change away."""
    s = settings or get_settings()
    scheduler.add_cron_job("intelligence.pass", s.cron_triage, job_intelligence_pass)
    scheduler.add_cron_job("themes.attention", s.cron_themes_attention, job_theme_attention)
    scheduler.add_cron_job("score", s.cron_score, job_score)  # after all closes


# ------------------------------------------------------------ decision shadow
def job_prescore(limit: int | None = None) -> None:
    """Decision-model PRE-score of fresh untriaged events (lessons/0021): one Jev call per
    event discovered in the last `triage_window_h` hours that has no row yet, at most
    `prescore_limit` per pass and `decision_daily_cap` per day. The triage step that
    follows ranks by these scores. Skipped (recorded, not failed) without a TypeSafe key
    or when disabled - triage then falls back to newest-first."""
    from sova.intelligence.decision_shadow import pending_prescore_events, shadow_score
    from sova.providers.decision import get_decision_provider

    def run(session):
        settings = get_settings()
        if not settings.decision_shadow_enabled:
            return {"skipped": "decision model disabled (SOVA_DECISION_SHADOW_ENABLED=0)"}
        if not settings.typesafe_api_key:
            return {"skipped": "SOVA_TYPESAFE_API_KEY not set; triage ranks newest-first"}
        provider = get_decision_provider(settings)
        events = pending_prescore_events(
            session,
            provider.name,
            limit=limit or settings.prescore_limit,
            window_h=settings.triage_window_h,
        )
        # 2,000 healthy calls take ~2 minutes; an outage stops after five failures in a
        # row, a slow provider after ten minutes - triage must still run this pass.
        return shadow_score(session, provider, events, settings=settings, max_seconds=600).as_dict()

    _record_run("prescore.job", "Decision-model pre-score job", run)


def job_decision_shadow(limit: int | None = None) -> None:
    """Jev shadow of triage (docs/research/jev-typesafe-2026-10.md): one decision-model
    call per event triaged since yesterday that has no shadow row yet; the answers land in
    `decision_shadow` NEXT TO triage's verdict, never instead of it. Skipped (recorded, not
    failed) without a TypeSafe key, when disabled, over the daily shadow cap
    (`decision_daily_cap`) or when the LLM budget is exhausted (`budget_guard` runs inside
    `shadow_score`, which also commits every 25 rows - lessons/0013)."""
    from sova.intelligence.decision_shadow import pending_shadow_events, shadow_score
    from sova.providers.decision import get_decision_provider

    def run(session):
        settings = get_settings()
        if not settings.decision_shadow_enabled:
            return {"skipped": "decision shadow disabled (SOVA_DECISION_SHADOW_ENABLED=0)"}
        if not settings.typesafe_api_key:
            return {"skipped": "SOVA_TYPESAFE_API_KEY not set; nothing to shadow triage with"}
        provider = get_decision_provider(settings)
        events = pending_shadow_events(session, provider.name, limit=limit or settings.triage_limit)
        return shadow_score(session, provider, events, settings=settings).as_dict()

    _record_run("decision.shadow.job", "Decision shadow job", run)
