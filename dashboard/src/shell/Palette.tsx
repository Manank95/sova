import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { lazy, Suspense, useMemo, useState } from "react";
import { searchQuery, strategiesQuery, usersQuery } from "../api/queries";
import type { SearchKind } from "../api/types";
import { formatStamp } from "../lib/format";
import { THEME_AXES, type Theme } from "../theme/sets";
import { useTheme } from "../theme/ThemeProvider";
import type { IconName } from "../ui";
import type { PaletteGroup, PaletteItem } from "../ui/CommandPalette";
import { useChainParam } from "./audit/chainRef";
import { useChatUi } from "./chat/ChatUi";
import { canControl, useStrategyAction, type StrategyActionKind } from "./controls";
import { useMe } from "./MeContext";
import { destinationsFor } from "./nav";
import { hitTarget, KIND_LABEL, matchesLocal, MIN_SEARCH, parseQuery, SEARCH_DEBOUNCE_MS, useDebounced, type HitTarget } from "./search";
import { displayLockReason } from "./useDisplaySync";
import { useViewAs } from "./UserMenu";

const CommandPalette = lazy(() => import("../ui/CommandPalette"));

interface PaletteProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

const KIND_ICON: Partial<Record<SearchKind, IconName>> = {
  instrument: "portfolio",
  strategy: "strategies",
  prediction: "intelligence",
  event: "reports",
  theme: "intelligence",
  report: "reports",
  source: "reports",
  agent: "intelligence",
  job: "operations",
  memory: "review",
  skill: "review",
  proposal: "review",
  audit: "operations",
};

/** The Display axes the palette offers besides the mode switch (plan §7.4: the switcher is
 * "also reachable from search"). Corners and the ticker stay on the Display page. */
const DISPLAY_AXES = [
  { axis: "palette", word: "Palette", keywords: ["colour", "color", "theme", "display"] },
  { axis: "font", word: "Fonts", keywords: ["font", "typeface", "type", "display"] },
  { axis: "density", word: "Density", keywords: ["rows", "spacing", "compact", "comfortable", "display"] },
] as const satisfies readonly { axis: keyof Theme; word: string; keywords: string[] }[];

const SCOPE_NOTE = {
  all: "Type > for pages and actions, $ for instruments, # for themes.",
  /** The same, for the owner: the audit log is searched only when asked for. */
  owner: "Type > for pages and actions, $ for instruments, # for themes, @ for the audit log.",
  actions: "Pages and actions only.",
  instruments: "Instruments only.",
  themes: "Themes only.",
  audit: "The audit log only: an action, an actor, an object id or a row id.",
} as const;

/**
 * The top search bar (plan §6.8): pages and actions the viewer may use, filtered here, plus
 * the server's search over instruments, strategies, calls, events and the rest, asked 200 ms
 * after typing stops and from two characters on. An owner action listed here opens the same
 * confirm dialog as its button; nothing acts from the palette directly.
 */
function PaletteBody({ onOpenChange }: Pick<PaletteProps, "onOpenChange">) {
  const me = useMe();
  const navigate = useNavigate();
  const viewAs = useViewAs();
  const chain = useChainParam();
  const act = useStrategyAction();
  const chat = useChatUi();
  const { theme, setTheme } = useTheme();
  const [raw, setRaw] = useState("");
  const owner = canControl(me);
  const parsed = useMemo(() => parseQuery(raw, { audit: owner }), [raw, owner]);
  const settled = useDebounced(parsed, SEARCH_DEBOUNCE_MS);
  const asks = settled.scope !== "actions" && settled.text.length >= MIN_SEARCH;
  const search = useQuery({ ...searchQuery(settled.text, settled.kinds), enabled: asks });
  const board = useQuery({ ...strategiesQuery, enabled: owner && me.sections.includes("performance") });

  // "View as" needs the list of people; only an owner who is not already previewing asks.
  const people = useQuery({ ...usersQuery, enabled: owner });
  const destinations = useMemo(() => destinationsFor(me), [me]);
  const nextMode = theme.mode === "night" ? "day" : "night";
  const targets = new Map<string, HitTarget>();

  const local: PaletteGroup[] = [];
  if (parsed.scope === "all" || parsed.scope === "actions") {
    const pages: PaletteItem[] = destinations.map((destination) => ({
      value: `page:${destination.id}`,
      label: destination.id === "settings" ? "Display settings" : destination.label,
      icon: destination.icon,
    }));
    if (me.sections.includes("portfolio")) pages.push({ value: "goto:allocation", label: "Allocation", keywords: ["target", "bounds", "capital", "portfolio"], icon: "portfolio" });
    // M6: the graph and the map, each with the sections that unlock it (intel/sections.ts).
    if (["news", "themes", "calls"].some((section) => me.sections.includes(section))) pages.push({ value: "goto:graph", label: "Open graph", keywords: ["network", "entities", "links", "relations"], icon: "intelligence" });
    if (["news", "themes", "performance"].some((section) => me.sections.includes(section))) pages.push({ value: "goto:map", label: "Open map", keywords: ["world", "countries", "heat", "geography"], icon: "intelligence" });
    if (chat.available) pages.push({ value: "goto:chat", label: "Chat history", keywords: ["conversations", "assistant", "ask"], icon: "chat" });
    // A Display choice is saved to the viewer's own account; while someone is previewed it
    // cannot be, so the entries are listed but do not run, and say why.
    const locked = displayLockReason(me) !== null;
    const lockedNote = locked ? "exit the preview first" : undefined;
    const actions: PaletteItem[] = [
      { value: "action:mode", label: `Switch to ${nextMode}`, keywords: ["theme", "dark", "light", "night", "day"], icon: nextMode === "day" ? "sun" : "moon", disabled: locked, note: lockedNote },
    ];
    for (const { axis, word, keywords } of DISPLAY_AXES) {
      for (const choice of THEME_AXES[axis]) {
        if (choice.value === theme[axis]) continue;
        actions.push({ value: `display:${axis}:${choice.value}`, label: `${word}: ${choice.label}`, sublabel: choice.note, keywords: [...keywords, "set", "switch"], icon: "settings", disabled: locked, note: lockedNote });
      }
    }
    if (chat.available) actions.push({ value: "action:chat", label: chat.open ? "Close chat" : "Open chat", keywords: ["ask", "assistant", "question"], icon: "chat" });
    if (me.viewing_as) actions.push({ value: "action:exit-preview", label: "Exit preview", keywords: ["view as"], icon: "eye" });
    if (owner) {
      for (const user of people.data ?? []) {
        if (user.id !== me.user.id && user.is_active !== false) actions.push({ value: `viewas:${user.id}`, label: `View as ${user.display_name}`, keywords: ["preview", user.email], icon: "eye" });
      }
      for (const row of board.data ?? []) {
        const offer = (kind: StrategyActionKind, verb: string, icon: IconName) =>
          actions.push({ value: `control:${kind}:${row.key}`, label: `${verb} ${row.key}`, sublabel: "Opens a confirmation first", keywords: [row.name], icon });
        if (row.status === "paper") offer("pause", "Pause", "pause");
        if (row.status === "paused") offer("resume", "Resume", "play");
        if ((row.positions_open ?? 0) > 0) offer("flatten", "Flatten", "close");
      }
    }
    const keep = (item: PaletteItem) => matchesLocal(parsed.text, item.label, item.keywords);
    // Owner actions and the Display choices are listed only once something is typed: sixteen
    // "Pause ..." rows are noise.
    const typed = parsed.text.length > 0;
    local.push({ label: "Pages", items: pages.filter(keep) });
    local.push({ label: "Actions", items: actions.filter((item) => keep(item) && (typed || !/^(control|viewas|display):/.test(item.value))) });
  }

  const fresh = asks && search.data?.q === settled.text ? search.data : undefined;
  // The chat agents are part of chat: without it in the plan, they are not offered either.
  const shown = (kind: SearchKind, id: string) => chat.available || kind !== "agent" || !id.startsWith("chat.");
  const found: PaletteGroup[] = (fresh?.groups ?? []).map((group) => ({
    label: KIND_LABEL[group.kind],
    items: group.hits.filter((hit) => shown(group.kind, hit.ref.id)).map((hit) => {
      const target = hitTarget(group.kind, hit);
      const value = `hit:${group.kind}:${hit.ref.id}`;
      targets.set(value, target);
      return {
        value,
        label: hit.label,
        // A proposal's summary or an agent's note is a model's wording: said beside it, and
        // shown as text like every other label.
        // `at` (an audit row's or a proposal's time) is an instant: shown in the viewer's time, and said so.
        sublabel: [hit.model_written ? "model-written text" : "", hit.sublabel, hit.at ? `${formatStamp(hit.at)} your time` : ""].filter(Boolean).join(" · ") || undefined,
        icon: KIND_ICON[group.kind],
        flagged: hit.needs_human_review,
        disabled: target.type === "later",
        note: target.type === "later" ? `opens in ${target.milestone}` : undefined,
      };
    }),
  }));
  const groups = [...local, ...found];

  const run = (value: string) => {
    const target = targets.get(value);
    if (target?.type === "strategy") void navigate({ to: "/strategies/$key", params: { key: target.key } });
    else if (target?.type === "instrument") void navigate({ to: "/instruments/$symbol", params: { symbol: target.symbol } });
    else if (target?.type === "chain") chain.open(target.kind, target.id);
    else if (target?.type === "theme") void navigate({ to: "/themes/$id", params: { id: target.id }, search: {} });
    else if (target?.type === "report" && target.ref) void navigate({ to: "/reports/$kind/$date", params: { kind: target.ref.kind, date: target.ref.date }, search: { market: target.ref.market, variant: target.ref.variant } });
    else if (target?.type === "report") void navigate({ to: "/reports", search: {} });
    else if (target?.type === "sources") void navigate({ to: "/news", search: { tab: "sources" } });
    else if (target?.type === "agent") void navigate({ to: "/calls", search: { row: target.key } });
    else if (target?.type === "graph") void navigate({ to: "/graph", search: { type: target.nodeType, id: target.id } });
    else if (target?.type === "job") void navigate({ to: "/ops", search: { tab: "jobs", job: target.key } });
    else if (target?.type === "audit") void navigate({ to: "/ops", search: { tab: "audit", id: target.id, row: target.id } });
    else if (target?.type === "review") void navigate({ to: "/review", search: { tab: target.tab === "waiting" ? undefined : target.tab } });
    else if (value === "goto:graph") void navigate({ to: "/graph", search: {} });
    else if (value === "goto:map") void navigate({ to: "/map", search: {} });
    else if (value === "action:mode") setTheme({ mode: nextMode });
    else if (value.startsWith("display:")) {
      const [, axis, choice] = value.split(":");
      setTheme({ [axis as keyof Theme]: choice } as Partial<Theme>);
    }
    else if (value === "action:exit-preview") viewAs(null);
    else if (value === "action:chat") chat.toggle();
    else if (value === "goto:chat") void navigate({ to: "/chat", search: {} });
    else if (value === "goto:allocation") void navigate({ to: "/portfolio", search: { tab: "allocation" } });
    else if (value.startsWith("viewas:")) viewAs(value.slice("viewas:".length));
    else if (value.startsWith("control:")) {
      const [, kind, ...key] = value.split(":");
      act({ kind: kind as StrategyActionKind, key: key.join(":") });
    } else {
      const page = destinations.find((destination) => `page:${destination.id}` === value);
      if (page) void navigate({ to: page.to });
    }
  };

  const waiting = parsed.scope !== "actions" && parsed.text.length >= MIN_SEARCH && !fresh && !search.isError;
  const nothing = groups.every((group) => group.items.length === 0);
  const status = search.isError && asks
    ? "Search did not answer. Pages and actions still work; try the search again in a moment."
    : waiting
      ? "Searching"
      : nothing && parsed.text.length > 0
        ? parsed.text.length < MIN_SEARCH && parsed.scope !== "actions"
          ? "Type one more character to search instruments, strategies, calls and events."
          : `Nothing matches "${parsed.text}".`
        : [parsed.scope === "all" && owner ? SCOPE_NOTE.owner : SCOPE_NOTE[parsed.scope], ...(fresh?.notes ?? [])].join(" ");

  return <CommandPalette open onOpenChange={onOpenChange} query={raw} onQueryChange={setRaw} groups={groups} onAction={run} status={status} />;
}

export function Palette({ open, onOpenChange }: PaletteProps) {
  if (!open) return null;
  return (
    <Suspense fallback={null}>
      <PaletteBody onOpenChange={onOpenChange} />
    </Suspense>
  );
}
