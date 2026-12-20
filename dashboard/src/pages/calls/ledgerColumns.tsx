import { Link } from "@tanstack/react-router";
import type { LedgerRow } from "../../api/types";
import { formatPct, formatShortStamp, formatStamp } from "../../lib/format";
import { Badge, Pct, type Column } from "../../ui";
import { OpenInGraph } from "../shared/OpenInGraph";
import { Horizon } from "./horizon";

const STATUS_WORDS: Record<string, string> = {
  open: "open",
  matured: "horizon passed, no bars to score with",
  invalidated: "invalidated",
  withdrawn: "withdrawn",
};

/** What became of a call: scored ones say whether they came true and their Brier. */
export function Outcome({ row }: { row: LedgerRow }) {
  if (row.hit === null || row.hit === undefined) return <span className="text-muted">{STATUS_WORDS[row.status] ?? row.status}</span>;
  return (
    <span className="whitespace-nowrap">
      {row.hit ? "came true" : "did not come true"}
      {typeof row.brier === "number" && <span className="text-muted">, Brier {row.brier.toFixed(3)}</span>}
      {typeof row.realized_move_pct === "number" && (
        <span className="text-muted">
          , moved <Pct value={row.realized_move_pct} signed digits={1} />
        </span>
      )}
    </span>
  );
}

function band(row: LedgerRow): string {
  const lo = row.magnitude_min_pct;
  const hi = row.magnitude_max_pct;
  if (typeof lo === "number" && typeof hi === "number") return `${formatPct(lo, 1)} to ${formatPct(hi, 1)}`;
  if (typeof lo === "number") return `at least ${formatPct(lo, 1)}`;
  if (typeof hi === "number") return `at most ${formatPct(hi, 1)}`;
  return "";
}

/** The model call that made this call was shown owner notes (M4). The row opens the audit
 * drawer, which lists the notes themselves to their owner. */
function steeredTitle(row: LedgerRow): string {
  const ids = row.memory_ids ?? [];
  const which = ids.length > 0 ? ` (${ids.map((id) => id.slice(0, 8)).join(", ")})` : "";
  return `Made with owner notes in the prompt${which}; open the row to see them in the audit chain`;
}

const registered: Column<LedgerRow> = {
  id: "registered",
  header: "Registered",
  cell: (row) => <span className="whitespace-nowrap" title={formatStamp(row.registered_at)}>{formatShortStamp(row.registered_at)}</span>,
  sortValue: (row) => row.registered_at,
};
const call: Column<LedgerRow> = {
  id: "call",
  header: "Call",
  primary: true,
  cell: (row) => (
    <span className="whitespace-nowrap">
      <span className="font-ui font-semibold">{row.symbol ?? row.market ?? "market"}</span> {row.direction}
      {band(row) && <span className="text-muted"> {band(row)}</span>}
      {row.follower_position && (
        <span className="ml-1.5">
          <Badge tone="info" title="A lot opened for this call is still held in your book">held</Badge>
        </span>
      )}
      {row.steered && (
        <span className="ml-1.5" data-steered>
          <Badge title={steeredTitle(row)}>with notes</Badge>
        </span>
      )}
    </span>
  ),
  sortValue: (row) => row.symbol ?? "",
};
const agent: Column<LedgerRow> = { id: "agent", header: "Agent", cell: (row) => row.agent ?? <span className="text-muted">none</span>, sortValue: (row) => row.agent ?? undefined };
const stated: Column<LedgerRow> = { id: "confidence", header: "Stated", align: "right", primary: true, cell: (row) => formatPct(row.confidence * 100, 0), sortValue: (row) => row.confidence };
const horizon: Column<LedgerRow> = { id: "horizon", header: "Horizon", primary: true, cell: (row) => <Horizon row={row} />, sortValue: (row) => row.horizon_end };
const outcome: Column<LedgerRow> = { id: "outcome", header: "Outcome", primary: true, cell: (row) => <Outcome row={row} />, sortValue: (row) => row.status };
const theme: Column<LedgerRow> = {
  id: "theme",
  header: "Theme",
  cell: (row) =>
    row.theme ? (
      <Link to="/themes/$id" params={{ id: row.theme.id }} search={{}} onClick={(event) => event.stopPropagation()} title={row.theme.title} className="whitespace-nowrap text-accent underline underline-offset-2">
        {row.theme.ref}
      </Link>
    ) : (
      <span className="text-muted">none</span>
    ),
};
// Model-written: text only.
const claim: Column<LedgerRow> = { id: "claim", header: "Claim", cell: (row) => <span className="line-clamp-2 max-w-[28rem] min-w-48 [overflow-wrap:anywhere]">{row.claim}</span> };

// The call's ego network (M6): its evidence, its theme, the entities it is about.
const graph: Column<LedgerRow> = { id: "graph", header: "Graph", cell: (row) => <OpenInGraph type="prediction" id={row.id} compact /> };

/** The full ledger. */
export const LEDGER_COLUMNS: Column<LedgerRow>[] = [registered, call, agent, stated, horizon, outcome, theme, claim, graph];
/** A ledger that already belongs to one agent or one theme: no need to repeat it per row. */
export const AGENT_LEDGER_COLUMNS: Column<LedgerRow>[] = [registered, call, stated, horizon, outcome, claim, graph];
export const THEME_LEDGER_COLUMNS: Column<LedgerRow>[] = [registered, call, agent, stated, horizon, outcome, claim, graph];
