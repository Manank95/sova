"""Watch-list matching: a theme's "watch next" items scored against later events."""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import func, select

from sova.intelligence import themes as th
from sova.intelligence.agents import ensure_agent, publish, take_messages
from sova.models import AgentMessage, Entity, EventEntity, Theme, ThemeEvent
from sova.models.themes import ThemeWatchHit, ThemeWatchItem
from tests.conftest import own_rows_only, requires_db
from tests.test_themes import FUTURE, MapThenAnalyse, _event, _index_of, _scenario, _vec

pytestmark = requires_db
T0 = FUTURE - timedelta(days=1)  # when the analysis that issued the items ran


class Embedder:
    """`embed(texts)` with chosen vectors per text; unknown texts get a far-away vector."""

    def __init__(self, vectors: dict[str, list[float]]):
        self.vectors, self.calls = vectors, 0

    def __call__(self, texts):
        self.calls += 1
        return [self.vectors.get(t) or _vec(abs(hash(t)) % 10_000 + 500) for t in texts]


def _theme(session, items, *, analysed_at=T0, status="active"):
    theme = Theme(
        title=f"ZZ watch theme {uuid.uuid4().hex[:6]}",
        summary="cause",
        status=status,
        stage="accelerating",
        first_seen_at=analysed_at - timedelta(days=2),
        last_event_at=analysed_at,
        last_analysed_at=analysed_at,
        attrs={
            "analysed_at": analysed_at.isoformat(),
            "watch_next": [{"what": w, "by_when": None} for w in items],
        },
    )
    session.add(theme)
    session.flush()
    return theme


def _count(session, model, theme):
    return session.execute(
        select(func.count(model.id)).where(model.theme_id == theme.id)
    ).scalar_one()


def test_items_are_stored_once_matched_once_and_scored(db_session):
    own_rows_only(db_session, Theme, AgentMessage)
    nonce = uuid.uuid4().hex[:6]
    bank = f"Zzbank{nonce}"
    item_a, item_b = f"ZZ {bank} decision on rates", "ZZ tanker incident in the strait"
    theme = _theme(db_session, [item_a, item_b])
    ent = Entity(kind="org", name=bank)
    db_session.add(ent)
    member = _event(db_session, f"ZZ {bank} member event", _vec(40), at=T0 - timedelta(hours=3))
    db_session.flush()
    db_session.add_all(
        [
            ThemeEvent(theme_id=theme.id, event_id=member.id, role="current"),
            EventEntity(event_id=member.id, entity_id=ent.id, role="subject"),
        ]
    )
    db_session.flush()
    embed = Embedder({item_a: _vec(21), item_b: _vec(22)})
    after = T0 + timedelta(hours=2)
    # wobble 0.5 -> similarity ~0.89; wobble 2.0 -> ~0.45 (between the two thresholds)
    strong = _event(db_session, "ZZ rates decided", _vec(21, 0.5, 1), at=after)
    named = _event(db_session, f"ZZ {bank} speaks", _vec(21, 2.0, 2), at=after)
    unnamed = _event(db_session, "ZZ somebody speaks", _vec(21, 2.0, 3), at=after)
    _event(db_session, "ZZ hindsight", _vec(21, 0.5, 4), at=T0 - timedelta(hours=1))
    flagged = _event(db_session, "ZZ injected", _vec(21, 0.5, 5), at=after)
    flagged.attrs = {**flagged.attrs, "injection_flag": True}
    dup = _event(db_session, "ZZ duplicate", _vec(21, 0.5, 6), at=after)
    dup.attrs = {**dup.attrs, "duplicate_of": str(strong.id)}
    _event(db_session, "ZZ retro fixture", _vec(21, 0.5, 7), at=after, source="fixture:episode")
    untriaged = _event(db_session, "ZZ untriaged", _vec(21, 0.5, 8), at=after)
    untriaged.triaged_at = None
    db_session.flush()

    rep = th.ThemeReport()
    assert th.sync_watch_items(db_session, theme, embed, rep) == 2
    assert th.sync_watch_items(db_session, theme, embed, rep) == 0  # same analysis: a no-op
    items = {
        i.what: i
        for i in db_session.execute(
            select(ThemeWatchItem).where(ThemeWatchItem.theme_id == theme.id)
        ).scalars()
    }
    assert items[item_a].issued_at == T0 and items[item_a].expires_at == T0 + timedelta(days=14)
    assert items[item_a].attrs["terms"] == [bank] and items[item_b].attrs["terms"] == []

    assert th.match_watch_items(db_session, FUTURE, as_of=FUTURE) == []  # never in retrodiction
    assert _count(db_session, ThemeWatchHit, theme) == 0
    hits = th.match_watch_items(db_session, FUTURE, rep)
    assert {h.event_id for h in hits} == {strong.id, named.id}
    assert {h.watch_item_id for h in hits} == {items[item_a].id}
    by_event = {h.event_id: h for h in hits}
    assert float(by_event[strong.id].similarity) > 0.8 and by_event[named.id].attrs == {
        "overlap": [bank]
    }
    for _ in range(3):  # repeated passes over the same window add nothing (lessons/0022)
        assert th.match_watch_items(db_session, FUTURE) == []
    assert _count(db_session, ThemeWatchHit, theme) == 2

    rate = th.watch_hit_rates(db_session, FUTURE, [theme.id])[theme.id]
    assert (rate["issued"], rate["hit"], rate["missed"], rate["open"]) == (2, 1, 0, 1)
    assert rate["rate"] == 0.5 and rate["rate_resolved"] == 1.0
    expired = th.watch_hit_rates(db_session, T0 + timedelta(days=15), [theme.id])[theme.id]
    assert (expired["missed"], expired["open"], expired["rate_resolved"]) == (1, 0, 0.5)
    lines = "\n".join(th.watch_status_lines(db_session, theme, FUTURE))
    assert "[HIT]" in lines and "ZZ rates decided" in lines and "[OPEN]" in lines
    assert "1 hit, 0 missed, 1 open of 2 issued" in lines

    # bounded boost of the research queue, once per message, through the message body only
    agent = ensure_agent(db_session, f"test.watch.{nonce}", "t", "research")
    m_hit = publish(
        db_session, agent, "event.triaged", {"event_id": str(strong.id), "priority": 0.55}
    )
    m_top = publish(
        db_session, agent, "event.triaged", {"event_id": str(named.id), "priority": 0.95}
    )
    m_other = publish(
        db_session, agent, "event.triaged", {"event_id": str(unnamed.id), "priority": 0.6}
    )
    db_session.flush()
    assert th.boost_watch_hits(db_session, hits, 0.15, rep) == 2
    assert th.boost_watch_hits(db_session, hits, 0.15, rep) == 0
    assert m_hit.body["priority"] == 0.632 and m_hit.body["watch_boost"]["from"] == 0.55
    assert m_top.body["priority"] == 1.0 and "watch_boost" not in m_other.body
    order = [m.id for m in take_messages(db_session, "event.triaged", limit=3, prioritize=True)]
    assert order == [m_top.id, m_hit.id, m_other.id]
    assert (rep.watch_items_new, rep.watch_hits, rep.watch_boosted) == (2, 2, 2)

    # a dormant theme's items are not matched
    theme.status = "dormant"
    _event(db_session, "ZZ rates decided again", _vec(21, 0.5, 9), at=FUTURE - timedelta(hours=1))
    assert th.match_watch_items(db_session, FUTURE) == []


def test_reissued_items_do_not_multiply_and_dropped_ones_are_retired(db_session):
    own_rows_only(db_session, Theme)
    keep, reword, drop, new = "ZZ keep item", "ZZ reworded item v1", "ZZ dropped item", "ZZ new"
    theme = _theme(db_session, [keep, reword, drop])
    embed = Embedder(
        {
            keep: _vec(31),
            reword: _vec(32),
            "ZZ reworded item v2": _vec(32, 0.2, 1),  # similarity ~0.98: the same item
            drop: _vec(33),
            new: _vec(34),
        }
    )
    rep = th.ThemeReport()
    th.sync_watch_items(db_session, theme, embed, rep)
    for k in range(1, 5):  # four later analyses listing the same things
        at = T0 + timedelta(hours=8 * k)
        theme.attrs = {
            **theme.attrs,
            "analysed_at": at.isoformat(),
            "watch_next": [{"what": w} for w in (keep, "ZZ reworded item v2", new, keep)],
        }
        th.sync_watch_items(db_session, theme, embed, rep)
        th.sync_watch_items(db_session, theme, embed, rep)
    rows = {
        i.what: i
        for i in db_session.execute(
            select(ThemeWatchItem).where(ThemeWatchItem.theme_id == theme.id)
        ).scalars()
    }
    assert sorted(rows) == sorted([keep, reword, drop, new]) and rep.watch_items_new == 4
    assert rows[keep].issued_at == T0 and rows[keep].attrs["reissued"] == 4  # deadline not moved
    assert rows[reword].retired_at is None and rows[reword].attrs["reissued"] == 4
    assert rows[drop].retired_at == T0 + timedelta(hours=8)
    assert rows[new].issued_at == T0 + timedelta(hours=8)


def test_a_failed_embedding_keeps_the_items_and_fills_them_later(db_session):
    own_rows_only(db_session, Theme)
    theme = _theme(db_session, ["ZZ item one"])
    rep = th.ThemeReport()

    def broken(texts):
        raise RuntimeError("embedding provider down")

    assert th.sync_watch_items(db_session, theme, broken, rep) == 1
    assert rep.errors and "watch embed" in rep.errors[0]
    item = db_session.execute(
        select(ThemeWatchItem).where(ThemeWatchItem.theme_id == theme.id)
    ).scalar_one()
    assert item.embedding is None
    assert th.match_watch_items(db_session, FUTURE) == []
    assert th.sync_watch_items(db_session, theme, Embedder({"ZZ item one": _vec(41)}), rep) == 0
    assert item.embedding is not None


def test_the_next_analysis_sees_its_earlier_items_with_hits(db_session, monkeypatch):
    inst, rates, gold, crypto, *_ = _scenario(db_session, monkeypatch)
    own_rows_only(db_session, AgentMessage)
    watch = "ZZ FOMC decision at the March meeting"

    def map_reply(prompt):
        idx = [_index_of(prompt, t) for t in ("Fed governor signals", "Gold has its", "Bitcoin")]
        return {
            "themes": [
                {"theme_ref": None, "title": "ZZ Hawkish Fed", "main_cause": "c", "storylines": idx}
            ]
        }

    def analysis(prompt):
        return {
            "title": "ZZ Hawkish Fed",
            "main_cause": "c",
            "stage": "accelerating",
            "watch_next": [{"what": watch, "by_when": "2031-03-19"}],
            "search_terms": ["Zzfed", "rate hike"],
        }

    class LLM(MapThenAnalyse):
        def embed(self, texts):
            return [_vec(11, 0.1, 777) if t == watch else _vec(900) for t in texts]

    rep = th.update_themes(db_session, LLM(map_reply, analysis), now=FUTURE)
    assert (rep.analysed, rep.watch_items_new, rep.watch_hits) == (1, 1, 0)
    theme = db_session.execute(select(Theme).where(Theme.title == "ZZ Hawkish Fed")).scalar_one()
    assert theme.attrs["search_terms"] == ["Zzfed", "rate hike"]

    later = FUTURE + timedelta(days=2)
    news = [
        _event(
            db_session,
            f"ZZ Fed hikes by 50bp ({i})",
            _vec(11, 0.1, 50 + i),
            at=later - timedelta(hours=i + 1),
        )
        for i in range(3)
    ]
    ref = th._ref(theme)
    seen = {}

    def map2(prompt):
        return {
            "themes": [
                {
                    "theme_ref": ref,
                    "title": theme.title,
                    "main_cause": "The hike arrived.",
                    "storylines": [_index_of(prompt, "Fed hikes by 50bp")],
                }
            ]
        }

    def analysis2(prompt):
        seen["prompt"] = prompt
        return {"title": theme.title, "main_cause": "c", "watch_next": [{"what": watch}]}

    passes = [th.update_themes(db_session, LLM(map2, analysis2), now=later) for _ in range(3)]
    assert [p.watch_hits for p in passes] == [3, 0, 0]  # once per (item, event)
    assert [p.watch_items_new for p in passes] == [0, 0, 0]  # the re-listed item is the same row
    assert "## Your earlier watch items" in seen["prompt"]
    assert "[HIT]" in seen["prompt"] and "Fed hikes by 50bp" in seen["prompt"]
    assert _count(db_session, ThemeWatchHit, theme) == 3
    assert {h.event_id for h in db_session.execute(
        select(ThemeWatchHit).where(ThemeWatchHit.theme_id == theme.id)
    ).scalars()} == {e.id for e in news}  # fmt: skip
