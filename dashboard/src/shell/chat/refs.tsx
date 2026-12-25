import { useNavigate } from "@tanstack/react-router";
import type { ChatRef } from "../../api/types";
import { parseReportId, type ReportRef } from "../../pages/reports/reportRef";
import { cx, InjectionFlag, isolate, Untrusted } from "../../ui";
import { NOUN, useChainParam } from "../audit/chainRef";

/** Where a cited row opens. `none`: no screen shows it, so it is a plain label. */
export type RefTarget =
  | { type: "chain"; kind: string; id: string }
  | { type: "strategy"; key: string }
  | { type: "instrument"; symbol: string }
  | { type: "theme"; id: string }
  | { type: "report"; ref: ReportRef }
  | { type: "page"; to: PagePath; search?: Record<string, string>; hash?: string }
  | { type: "none" };

type PagePath = "/" | "/strategies" | "/portfolio" | "/calls" | "/themes" | "/news" | "/reports" | "/review";

/** The rows the audit drawer can start from. */
const CHAIN_KINDS: ReadonlySet<string> = new Set(["prediction", "event", "fill", "order", "decision", "position", "lot", "signal"]);

/** A `view` ref names a read tool whose result was a whole screen, not one row. */
const VIEWS: Record<string, RefTarget> = {
  book_summary: { type: "page", to: "/" },
  attention: { type: "page", to: "/", hash: "attention" },
  activity: { type: "page", to: "/" },
  strategies_board: { type: "page", to: "/strategies" },
  portfolio_summary: { type: "page", to: "/portfolio" },
  exposure: { type: "page", to: "/portfolio" },
  positions: { type: "page", to: "/portfolio", search: { tab: "positions" } },
  orders: { type: "page", to: "/portfolio", search: { tab: "blotter", blotter: "orders" } },
  fills: { type: "page", to: "/portfolio", search: { tab: "blotter", blotter: "fills" } },
  allocations: { type: "page", to: "/portfolio", search: { tab: "allocation" } },
  risk_limits: { type: "page", to: "/portfolio", search: { tab: "limits" } },
  scoreboard: { type: "page", to: "/calls" },
  calibration: { type: "page", to: "/calls" },
  predictions: { type: "page", to: "/calls" },
  themes: { type: "page", to: "/themes" },
  events: { type: "page", to: "/news" },
  ticker: { type: "page", to: "/news" },
  sources: { type: "page", to: "/news", search: { tab: "sources" } },
  reports_index: { type: "page", to: "/reports" },
};

function refTarget(ref: Pick<ChatRef, "kind" | "id">): RefTarget {
  if (CHAIN_KINDS.has(ref.kind)) return { type: "chain", kind: ref.kind, id: ref.id };
  if (ref.kind === "strategy") return { type: "strategy", key: ref.id };
  if (ref.kind === "instrument") return { type: "instrument", symbol: ref.id };
  if (ref.kind === "theme") return { type: "theme", id: ref.id };
  if (ref.kind === "report") {
    const parsed = parseReportId(ref.id);
    return parsed ? { type: "report", ref: parsed } : { type: "page", to: "/reports" };
  }
  if (ref.kind === "proposal") return { type: "page", to: "/review" };
  if (ref.kind === "view" && Object.hasOwn(VIEWS, ref.id)) return VIEWS[ref.id]!;
  return { type: "none" };
}

/** What a ref is, in a word: "call", "theme", "screen". */
export function refNoun(kind: string): string {
  if (Object.hasOwn(NOUN, kind)) return NOUN[kind]!;
  if (kind === "view") return "screen";
  return kind.replace(/_/g, " ");
}

/** Opens a cited row: the audit drawer for a chain row, its page for the rest. `after` runs
 * once something opened (the dock closes itself when it covers the page). */
export function useOpenRef(after?: (target: RefTarget) => void): (ref: Pick<ChatRef, "kind" | "id">) => void {
  const navigate = useNavigate();
  const chain = useChainParam();
  return (ref) => {
    const target = refTarget(ref);
    if (target.type === "chain") chain.open(target.kind, target.id);
    else if (target.type === "strategy") void navigate({ to: "/strategies/$key", params: { key: target.key }, search: {} });
    else if (target.type === "instrument") void navigate({ to: "/instruments/$symbol", params: { symbol: target.symbol }, search: {} });
    else if (target.type === "theme") void navigate({ to: "/themes/$id", params: { id: target.id }, search: {} });
    else if (target.type === "report") void navigate({ to: "/reports/$kind/$date", params: { kind: target.ref.kind, date: target.ref.date }, search: { market: target.ref.market, variant: target.ref.variant } });
    else if (target.type === "page") void navigate({ to: target.to, search: target.search ?? {}, hash: target.hash });
    else return;
    after?.(target);
  };
}

/** The accessible name of a control that opens a ref: the flag is part of it (lessons/0029).
 * The label is isolated, so a direction mark in it cannot move the flag's words. */
function refName(ref: ChatRef): string {
  const what = `${refNoun(ref.kind)}${ref.label ? `: ${isolate(ref.label)}` : ""}`;
  return `${ref.n ? `Source ${ref.n}, ` : ""}${what}${ref.flagged ? " (flagged: possible injected instruction)" : ""}`;
}

// Centred on the line it sits in (`align-middle`), and its digits centred in it.
const NUMBER = "relative -top-px inline-flex h-[1.125rem] min-w-[1.125rem] shrink-0 items-center justify-center rounded-cell border border-line bg-raised px-1 align-middle font-data text-meta leading-none tabular-nums";

/** The small numbered mark of a citation. A button when the row has a screen to open. */
export function RefChip({ source: ref, onOpen, className }: { source: ChatRef; onOpen: (ref: ChatRef) => void; className?: string }) {
  const opens = refTarget(ref).type !== "none";
  if (!opens) {
    return (
      <span data-cite={ref.n} title={refName(ref)} className={cx(NUMBER, "text-muted", className)}>
        {ref.n}
      </span>
    );
  }
  return (
    <button type="button" data-cite={ref.n} aria-label={refName(ref)} title={refName(ref)} onClick={() => onOpen(ref)} className={cx(NUMBER, "text-accent hover:border-accent hover:bg-surface", className)}>
      {ref.n}
    </button>
  );
}

/**
 * The rows something rests on, one per line: number, what it is, its label. A label can be a
 * headline, so it is direction-isolated text that wraps anywhere; a flagged one carries the
 * flag, and text Sova fetched rather than wrote is marked as such.
 */
export function RefList({ refs, onOpen, label }: { refs: readonly ChatRef[]; onOpen: (ref: ChatRef) => void; label: string }) {
  if (refs.length === 0) return null;
  return (
    <ul aria-label={label} className="m-0 flex list-none flex-col gap-1 p-0 text-data">
      {refs.map((ref) => (
        <li key={`${ref.kind}:${ref.id}`} className="flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-0.5">
          {ref.n ? <RefChip source={ref} onOpen={onOpen} /> : null}
          <span className="shrink-0 text-muted">{refNoun(ref.kind)}</span>
          {ref.n || refTarget(ref).type === "none" ? (
            <Untrusted className="min-w-0 [overflow-wrap:anywhere]">{ref.label || ref.id}</Untrusted>
          ) : (
            <button type="button" aria-label={refName(ref)} onClick={() => onOpen(ref)} className="min-w-0 text-left text-accent underline underline-offset-2 [overflow-wrap:anywhere]">
              <Untrusted>{ref.label || ref.id}</Untrusted>
            </button>
          )}
          {ref.untrusted && <span className="shrink-0 text-muted">(fetched text)</span>}
          {ref.flagged && <InjectionFlag />}
        </li>
      ))}
    </ul>
  );
}
