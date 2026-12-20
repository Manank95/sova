import { useRouterState } from "@tanstack/react-router";
import type { ChatContext, ChatContextRef } from "../../api/types";
import { refNoun } from "./refs";

/** The contract's limits (`ChatContext`, schemas.py): what does not fit is left out. */
const MAX_ROUTE = 300;
const MAX_KIND = 40;
const MAX_ID = 100;
const MAX_REFS = 20;

const fits = (ref: ChatContextRef) => ref.kind.length > 0 && ref.kind.length <= MAX_KIND && ref.id.length > 0 && ref.id.length <= MAX_ID;

const segment = (value: string | undefined) => {
  try {
    return value ? decodeURIComponent(value) : "";
  } catch {
    return value ?? "";
  }
};

/** The rows the address itself names: the strategy, theme, instrument or report of the page,
 * and the row the audit drawer is open on. */
function refsOfLocation(pathname: string, search: Record<string, unknown>): ChatContextRef[] {
  const refs: ChatContextRef[] = [];
  const [, first, second, third] = pathname.split("/");
  if (first === "strategies" && second) refs.push({ kind: "strategy", id: segment(second) });
  if (first === "themes" && second) refs.push({ kind: "theme", id: segment(second) });
  if (first === "instruments" && second) refs.push({ kind: "instrument", id: segment(second) });
  if (first === "reports" && second && third) {
    const query = new URLSearchParams();
    if (typeof search.market === "string") query.set("market", search.market);
    if (typeof search.variant === "string") query.set("variant", search.variant);
    refs.push({ kind: "report", id: `${segment(second)}/${segment(third)}${query.size ? `?${query}` : ""}` });
  }
  if (typeof search.chain === "string") {
    const colon = search.chain.indexOf(":");
    if (colon > 0 && colon < search.chain.length - 1) refs.push({ kind: search.chain.slice(0, colon), id: search.chain.slice(colon + 1) });
  }
  return refs.filter(fits);
}

/** What would be sent as page context: the route, the rows the address names, and any rows
 * pinned by an "Ask about this" button. */
export function usePageContext(pinned: readonly ChatContextRef[]): ChatContext {
  const location = useRouterState({ select: (state) => state.location });
  const refs: ChatContextRef[] = [];
  for (const ref of [...pinned.filter(fits), ...refsOfLocation(location.pathname, location.search)]) {
    if (!refs.some((seen) => seen.kind === ref.kind && seen.id === ref.id)) refs.push(ref);
  }
  return { route: `${location.pathname}${location.searchStr}`.slice(0, MAX_ROUTE), refs: refs.slice(0, MAX_REFS) };
}

const short = (id: string) => (id.length > 14 && /^[0-9a-f-]+$/i.test(id) ? `${id.slice(0, 8)}…` : id);

/** The context as the chip shows it, the address exactly as it is sent:
 * "strategy call_follower, on /strategies/call_follower?tab=calls". */
export function contextWords(context: ChatContext): string {
  const route = context.route || "/";
  const rows = (context.refs ?? []).map((ref) => `${refNoun(ref.kind)} ${short(ref.id)}`);
  const page = route === "/" ? "the Desk (/)" : route;
  return rows.length > 0 ? `${rows.join(", ")}, on ${page}` : page;
}

/**
 * Starter questions for an empty conversation, specific to what is on screen. A question that
 * says "this theme" only makes sense when the context travels with it, so without context the
 * general ones are offered.
 */
export function suggestions(context: ChatContext | null): string[] {
  const refs = context?.refs ?? [];
  const of = (kind: string) => refs.find((ref) => ref.kind === kind)?.id;
  const path = (context?.route ?? "").split("?")[0] ?? "";
  const strategy = of("strategy");
  const instrument = of("instrument");
  if (of("position") || of("lot") || of("fill") || of("order")) return ["Why do we hold this position?", "What would have to happen for this position to be closed?"];
  if (of("decision")) return ["Why was this decision made, and which risk checks did it pass or fail?"];
  if (of("prediction")) return ["What was this call based on?", "How have similar calls by this agent scored?"];
  if (of("event")) return ["What does this event mean for the book?", "Which open calls and themes does this event touch?"];
  if (strategy) return [`Why did ${strategy} last trade?`, `How is ${strategy} doing against its baseline?`, `What is ${strategy} holding now, and why?`];
  if (of("theme")) return ["What is driving this theme now?", "Which open calls and positions rest on this theme?"];
  if (of("report")) return ["Summarise what this report says and what changed since the last one.", "Which positions does this report bear on?"];
  if (instrument) return [`What do we hold in ${instrument}, and why?`, `Which calls and events name ${instrument}?`];
  if (path.startsWith("/portfolio")) return ["Where is the risk concentrated right now?", "How is capital split across strategies against their targets?"];
  if (path.startsWith("/strategies")) return ["Which strategies are beating their baseline, and which are not?", "Which strategy traded most recently, and why?"];
  if (path.startsWith("/calls")) return ["Which agents are worst calibrated?", "Which open calls mature this week?"];
  if (path.startsWith("/themes")) return ["Which themes gained the most events in the last three days?", "Which themes carry the most exposure?"];
  if (path.startsWith("/news")) return ["What are the most important events of the last day?", "Which events are waiting for research?"];
  if (path.startsWith("/reports")) return ["Which reports were written this week?", "What changed in the latest weekly review?"];
  if (path.startsWith("/review")) return ["Which proposals are waiting, and what does each rest on?"];
  return ["Is anything wrong right now?", "What did the book do today, and why?", "What is waiting on me?"];
}
