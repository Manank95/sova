import type { AttentionOut, EventRow, ExposureBar, LedgerRow, ScoreboardRow, ThemeDetail, ThemeRow } from "../api/types";
import { usd } from "./harness";

// Canned rows of the M2 contract. Each builder gives a complete, typical row; a test overrides
// the fields it is about.

export function ledgerRow(patch: Partial<LedgerRow> = {}): LedgerRow {
  return {
    id: "p1",
    registered_at: "2026-12-18T13:30:00Z",
    agent: "index_calls",
    strategy: "index_calls",
    symbol: "IWM",
    market: "US",
    direction: "up",
    confidence: 0.54,
    horizon_end: "2026-12-18T21:00:00Z",
    status: "scored",
    mode: "live",
    claim: "IWM closes above the previous close",
    hit: true,
    brier: 0.2116,
    skill_version_id: null,
    magnitude_min_pct: null,
    magnitude_max_pct: null,
    seconds_to_horizon: null,
    scored_at: "2026-12-18T23:00:00Z",
    realized_move_pct: 0.71,
    realized_direction: "up",
    follower_position: false,
    theme: null,
    steered: false,
    memory_ids: [],
    ...patch,
  };
}

export function scoreRow(patch: Partial<ScoreboardRow> = {}): ScoreboardRow {
  return {
    key: "index_calls",
    is_baseline: false,
    baseline_of: null,
    scored: 40,
    hit_rate: 0.6,
    brier: 0.24,
    mean_confidence: 0.58,
    open: 2,
    unscorable: 1,
    other: 0,
    baselines: [],
    followed: null,
    evidence: { ledger: "B52", scored: 12, needed: 40, unit: "scored sessions", since: null, ready: false, text: "12 of 40 scored sessions needed (ledger B52)" },
    steered_n: 0,
    ...patch,
  };
}

export const ATTENTION_OK: AttentionOut = {
  status: "ok",
  fetched_at: "2026-12-20T01:10:00Z",
  fresh: true,
  timespan: "7d",
  coverage_pct: 0.09,
  coverage_ratio: 2.06,
  tone: -3.1,
  tone_delta: 0.7,
  text: "coverage 2.1x its 7-day average, tone 0.7 higher",
  query: "Hormuz tanker",
};

export function exposureBar(patch: Partial<ExposureBar> = {}): ExposureBar {
  return { key: "news:t1", label: "Hormuz", exposure: usd("1500.00"), pct: 1.5, pct_of_capital: 1.5, cap_pct: 15, cap_key: "news_theme_exposure_pct", cap_basis: "capital", over: false, detail: "held and pending buys tied to this theme's calls", ref: { kind: "theme", id: "t1" }, ...patch };
}

export function themeRow(patch: Partial<ThemeRow> = {}): ThemeRow {
  return {
    id: "t1",
    ref: "T-0000t1",
    title: "Hormuz tanker attacks rebuild the crude risk premium",
    summary: "Attacks on tankers keep the supply-risk premium rebuilding.",
    stage: "accelerating",
    status: "active",
    first_seen_at: "2026-11-18T22:00:00Z",
    last_event_at: "2026-12-19T22:00:00Z",
    last_analysed_at: "2026-12-19T11:10:00Z",
    events: 240,
    events_72h: 13,
    watch: { issued: 38, hit: 14, missed: 13, open: 11, rate: 0.368, rate_resolved: 0.519 },
    watch_steered: 0,
    attention: ATTENTION_OK,
    exposure: exposureBar(),
    open_calls: 2,
    merged_into: null,
    analysis_withheld: false,
    ...patch,
  };
}

export function themeDetail(patch: Partial<ThemeDetail> = {}): ThemeDetail {
  return {
    ...themeRow(),
    causal_chain: ["Blockade raises tanker transit risk", "Insurers lift war-risk premiums", "Brent reprices the supply risk"],
    affected: [{ symbol: "XLE", direction: "up", why: "Upstream earnings track crude" }],
    outliers: [{ symbol: "INDA", direction: "down", why: "The import-bill channel has not shown up" }],
    watch_next: [{ what: "Qatar announces an LNG force majeure", by_when: "2027-01-01" }],
    search_terms: ["Hormuz"],
    history: [],
    previous_reading: null,
    calls: [],
    positions: [],
    attention_series: [],
    merged_from: [],
    merged_at: null,
    reactivated_at: null,
    withheld: [],
    notes: [],
    ...patch,
  };
}

export function eventRow(patch: Partial<EventRow> = {}): EventRow {
  return {
    id: "e1",
    title: "Fed holds rates, signals two cuts",
    summary: "The committee held the target range and pencilled in two cuts.",
    occurred_at: "2026-12-19T19:00:00Z",
    discovered_at: "2026-12-19T19:05:00Z",
    triaged: true,
    triaged_at: "2026-12-19T19:10:00Z",
    importance: 0.72,
    market_relevance: 0.8,
    prescore: 0.6,
    event_type: "macro.rates",
    horizon: "weeks",
    tags: [],
    country: "US",
    symbols: ["TLT", "IWM"],
    affected_entities: ["Federal Reserve"],
    why: "A policy decision with a changed path.",
    source: "rss.fed",
    source_count: 3,
    outlets: 3,
    sources: ["rss.fed"],
    theme: { id: "t2", ref: "T-0000t2", title: "Rates path" },
    swarm: { state: "opened", reason: "", priority: 0.58, at: "2026-12-19T19:12:00Z", watch_boosted: false, same_story_as: null },
    watch_hit: null,
    needs_human_review: false,
    duplicates: 0,
    ...patch,
  };
}

