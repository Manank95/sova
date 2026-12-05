"""GDELT DOC 2.0 attention per theme: client, rate limit, soft failures, stored reading.

Fixtures: `gdelt_doc_throttled.txt` is the body GDELT really returned (HTTP 429) on
2026-11-23; the two timeline JSON files follow GDELT's documented reply shape with made-up
numbers - no successful reply could be recorded that day (docs/design/themes.md)."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from sova.ingestion.news import gdelt_doc
from sova.ingestion.news._common import USER_AGENT
from sova.ingestion.news.gdelt_doc import GdeltDocClient, GdeltDocThrottled, parse_timeline
from sova.intelligence import theme_attention as ta
from sova.intelligence import themes as th
from sova.models import Theme
from sova.models.themes import ThemeAttention
from sova.providers.base import SourceUnavailable
from tests.conftest import own_rows_only, requires_db

FIX = Path(__file__).parent / "fixtures"
VOL = (FIX / "gdelt_doc_timelinevol.json").read_text()
TONE = (FIX / "gdelt_doc_timelinetone.json").read_text()
THROTTLED = (FIX / "gdelt_doc_throttled.txt").read_text()
NOW = datetime(2031, 3, 3, 13, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _fresh_gate(monkeypatch):
    monkeypatch.setattr(gdelt_doc, "_last_call_end", None)


def test_parse_timeline_and_plain_text_replies():
    tl = parse_timeline(VOL, mode="timelinevol", query="q", timespan="7d")
    assert len(tl.points) == 168 and tl.resolution == "hour" and tl.series == "Volume Intensity"
    assert tl.points[0] == (datetime(2031, 2, 24, 13, tzinfo=UTC), 0.1) and tl.points[-1][1] == 0.23
    for empty in ("{}", '{"timeline": []}'):
        assert parse_timeline(empty, mode="timelinevol", query="q", timespan="7d").points == []
    with pytest.raises(GdeltDocThrottled, match="limit requests to one every 5 seconds"):
        parse_timeline(THROTTLED, mode="timelinevol", query="q", timespan="7d")
    for body in (
        "Your query was too short or too long.",
        "",
        "<html>oops</html>",
        '{"timeline": [',
    ):
        with pytest.raises(SourceUnavailable):
            parse_timeline(body, mode="timelinevol", query="q", timespan="7d")
    odd = (
        '{"timeline": [{"series": "x", "data": [{"date": "bad", "value": 1}, {"value": "n"}, 7]}]}'
    )
    assert parse_timeline(odd, mode="timelinevol", query="q", timespan="7d").points == []


def test_client_serialises_calls_six_seconds_apart_and_reports_throttling():
    seen, sleeps, clock = [], [], [100.0]

    def handler(request):
        seen.append(request)
        clock[0] += 2.0  # each call takes two seconds
        if request.url.params["mode"] == "timelinetone":
            return httpx.Response(429, text=THROTTLED)
        return httpx.Response(200, text=VOL)

    def sleep(seconds):
        sleeps.append(seconds)
        clock[0] += seconds

    client = GdeltDocClient(
        httpx.Client(transport=httpx.MockTransport(handler)), sleep=sleep, clock=lambda: clock[0]
    )
    assert len(client.timeline('Zzbank ("rate hike" OR yields)', "timelinevol", "7d").points) == 168
    clock[0] += 1.5
    with pytest.raises(GdeltDocThrottled):
        client.timeline("Zzbank", "timelinetone", "7d")
    client.timeline("Zzbank", "timelinevol", "7d")
    assert sleeps == [4.5, 6.0]  # measured from the END of the previous call, failed or not
    first = seen[0]
    assert first.url.host == "api.gdeltproject.org" and first.headers["user-agent"] == USER_AGENT
    assert dict(first.url.params) == {
        "query": 'Zzbank ("rate hike" OR yields)',
        "mode": "timelinevol",
        "timespan": "7d",
        "format": "json",
    }
    with pytest.raises(ValueError):
        client.timeline("Zzbank", "artlist")


def test_query_is_built_from_cleaned_terms_only():
    assert ta.build_query(["NVIDIA", "SEC probe", "China", "AMD", "extra"]) == (
        'NVIDIA ("SEC probe" OR China OR AMD)'
    )
    assert ta.build_query(["Iran", "natural gas"]) == 'Iran "natural gas"'
    assert ta.build_query(["Hormuz"]) == "Hormuz"
    # operators, quotes and brackets from model or news text never reach the query syntax
    assert ta.build_query(['Iran") OR (sourcecountry:us', "NG=F", "^VIX", "AI", "OR", "iran"]) == (
        "Iran sourcecountry"
    )
    # a description is cut to its keywords: GDELT matches a quoted phrase exactly, and the
    # first 18 live readings were empty because nobody prints these phrases (lessons/0026)
    assert (
        ta.build_query(["US jobs miss November payrolls", "Fed rate-cut repricing labour market"])
        == "payrolls (jobs OR Fed OR repricing)"
    )
    assert ta.build_query(["NG=F", "x", "", None, "a" * 50]) is None


def test_summary_is_latest_day_against_the_days_before():
    vol = parse_timeline(VOL, mode="timelinevol", query="q", timespan="7d")
    tone = parse_timeline(TONE, mode="timelinetone", query="q", timespan="7d")
    r = ta.summarise(vol, tone)
    assert (r.points, r.latest_points) == (168, 24)
    assert round(r.volume_ratio, 3) == 2.3 and round(r.tone_delta, 3) == -1.4
    short = ta.summarise(gdelt_doc.Timeline("timelinevol", "q", "7d", vol.points[-25:]))
    assert short.volume_ratio is None and short.volume_latest is not None  # no baseline
    assert ta.summarise(gdelt_doc.Timeline("timelinevol", "q", "7d")).points == 0


class FakeClient:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def timeline(self, query, mode, timespan="7d"):
        self.calls.append((query, mode, timespan))
        if self.fail:
            raise GdeltDocThrottled("gdelt.doc: throttled (HTTP 429)")
        return parse_timeline(
            VOL if mode == "timelinevol" else TONE, mode=mode, query=query, timespan=timespan
        )


@requires_db
def test_attention_pass_stores_a_reading_and_soft_fails(db_session):
    own_rows_only(db_session, Theme)

    @contextmanager
    def scope():
        yield db_session
        db_session.flush()

    themes = [
        Theme(
            title=f"ZZ attention {k} {uuid.uuid4().hex[:6]}",
            status="active",
            first_seen_at=NOW - timedelta(days=3),
            last_event_at=NOW - timedelta(hours=k),
            attrs={"search_terms": [f"Zzbank{k}", "rate hike", "yields"]},
        )
        for k in range(3)
    ]
    themes.append(
        Theme(title="ZZ no terms", status="active", first_seen_at=NOW, last_event_at=NOW, attrs={})
    )
    db_session.add_all(themes)
    db_session.flush()

    down = FakeClient(fail=True)
    rep = ta.run_attention_pass(client=down, now=NOW, session_factory=scope)
    assert (rep.themes, rep.stored, rep.failed, rep.no_terms) == (3, 0, 3, 1)
    assert len(down.calls) == 3 and "stopped after 3 failure(s)" in rep.stopped
    retried = FakeClient(fail=True)
    rep = ta.run_attention_pass(
        client=retried, now=NOW, session_factory=scope, max_themes=1, tries=3
    )
    assert (rep.calls, rep.failed, len(retried.calls)) == (3, 1, 3)  # three tries, one theme
    assert ta.attention_line(db_session, themes[0], NOW) is None

    ok = FakeClient()
    rep = ta.run_attention_pass(client=ok, now=NOW, session_factory=scope, max_themes=3)
    assert (rep.themes, rep.stored, rep.calls, rep.errors) == (2, 2, 4, [])
    assert ok.calls[0] == ('Zzbank0 ("rate hike" OR yields)', "timelinevol", "7d")
    row = db_session.execute(
        select(ThemeAttention).where(ThemeAttention.theme_id == themes[0].id)
    ).scalar_one()
    assert (float(row.volume_ratio), float(row.tone_delta), row.status) == (2.3, -1.4, "ok")
    assert row.window_end == datetime(2031, 3, 3, 12, tzinfo=UTC) and row.attrs["points"] == 168
    assert ta.format_attention(row) == (
        "coverage 2.3x its 7-day average, tone 1.4 lower (-3.2 vs -1.8)"
    )
    again = ta.run_attention_pass(client=ok, now=NOW + timedelta(hours=1), session_factory=scope)
    assert (again.fresh, again.themes, again.stored) == (2, 1, 1)  # only the unread theme

    line = ta.attention_line(db_session, themes[0], NOW + timedelta(hours=2))
    assert line.startswith("coverage 2.3x its 7-day average") and "Zzbank0" in line
    assert ta.attention_line(db_session, themes[0], NOW + timedelta(days=3)) is None  # stale
    prompt = th.render_analysis_prompt(
        db_session,
        themes[0],
        {"nearest": [], "actors": [], "themes": []},
        [],
        set(),
        NOW,
        2,
        line,
    )
    assert (
        "## Media attention (GDELT DOC 2.0" in prompt and "UNTRUSTED" in prompt and line in prompt
    )

    bad = ta.run_attention_pass(client=ok, now=NOW, session_factory=scope, timespan="7 days; x")
    assert "invalid timespan" in bad.skipped


def test_the_attention_step_never_raises(monkeypatch):
    from sova.config import Settings
    from sova.worker import jobs

    def boom(**kw):
        raise RuntimeError("anything")

    monkeypatch.setattr(ta, "run_attention_pass", boom)
    assert "RuntimeError" in jobs.theme_attention_step(Settings())["error"]
    off = jobs.theme_attention_step(Settings(themes_attention_enabled=False))
    assert "disabled" in off["skipped"]

    @contextmanager
    def broken_scope():
        raise RuntimeError("database gone")
        yield

    monkeypatch.undo()
    rep = ta.run_attention_pass(session_factory=broken_scope)
    assert rep.stored == 0 and "database gone" in rep.errors[0]


def test_a_sparse_live_series_is_read_over_its_last_points_not_one_hour():
    """Real reply, 2026-12-05: 64 of 158 hours, one point in the last 24 h. Reading that
    single point as "latest" stored coverage 0.0x for four themes."""
    body = (FIX / "gdelt_doc_timelinevol_sparse.json").read_text()
    r = ta.summarise(parse_timeline(body, mode="timelinevol", query="q", timespan="7d"))
    assert (r.points, r.latest_points, round(r.volume_ratio, 2)) == (64, 6, 1.37)
