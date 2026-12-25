import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { callFacetsQuery } from "../../api/intel";
import type { LedgerRow } from "../../api/types";
import { formatPct, formatShortStamp, formatStamp } from "../../lib/format";
import { Badge, Pct, Untrusted, type Column } from "../../ui";
import { Horizon } from "./horizon";
import { nameOf } from "./names";

const STATUS_WORDS: Record<string, string> = {
  open: "Open",
  matured: "Time is up, no prices to score it with",
  invalidated: "Called off",
  withdrawn: "Withdrawn",
};

/** What became of a call: whether it came true and how far the price moved. */
export function Outcome({ row }: { row: LedgerRow }) {
  if (row.hit === null || row.hit === undefined) return <span className="text-muted">{STATUS_WORDS[row.status] ?? row.status}</span>;
  return (
    <span className="flex flex-col whitespace-nowrap" title={typeof row.brier === "number" ? `Brier score of this call: ${row.brier.toFixed(3)} (0 is perfect)` : undefined}>
      <span>{row.hit ? "Came true" : "Did not come true"}</span>
      {typeof row.realized_move_pct === "number" && (
        <span className="text-muted">
          moved <Pct value={row.realized_move_pct} signed digits={1} />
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

function AgentName({ agent }: { agent: string | null | undefined }) {
  const facets = useQuery(callFacetsQuery).data;
  if (!agent) return <span className="text-muted">none</span>;
  return (
    <span title={agent} className="line-clamp-2 max-w-56 min-w-28">
      {nameOf(facets, "agent", agent)}
    </span>
  );
}

const Made = ({ at }: { at: string }) => (
  <time dateTime={at} title={formatStamp(at)} className="whitespace-nowrap">
    {formatShortStamp(at)}
  </time>
);

const call: Column<LedgerRow> = {
  id: "call",
  header: "Call",
  primary: true,
  width: "w-2/5 min-w-48",
  cell: (row) => (
    <span className="flex min-w-0 flex-col">
      <span className="flex flex-wrap items-center gap-x-1.5">
        <span className="font-semibold">{row.symbol ?? row.market ?? "market"}</span> {row.direction}
        {band(row) && <span className="text-muted">{band(row)}</span>}
        {row.follower_position && (
          <Badge tone="info" title="A position opened for this call is still held in your book">
            held
          </Badge>
        )}
        {row.steered && (
          <span data-steered>
            <Badge title={steeredTitle(row)}>with notes</Badge>
          </span>
        )}
      </span>
      {/* Model-written: text only. */}
      <span title={row.claim} className="line-clamp-1 [overflow-wrap:anywhere] text-muted">
        {row.claim}
      </span>
    </span>
  ),
  sortValue: (row) => row.symbol ?? "",
};
const made: Column<LedgerRow> = { id: "registered", header: "Made", cell: (row) => <Made at={row.registered_at} />, sortValue: (row) => row.registered_at };
const agent: Column<LedgerRow> = { id: "agent", header: "Made by", cell: (row) => <AgentName agent={row.agent} />, sortValue: (row) => row.agent ?? undefined };
const stated: Column<LedgerRow> = {
  id: "confidence",
  header: "Chance given",
  help: "How likely the forecaster said this was when it made the call.",
  align: "right",
  primary: true,
  cell: (row) => formatPct(row.confidence * 100, 0),
  sortValue: (row) => row.confidence,
};
const horizon: Column<LedgerRow> = { id: "horizon", header: "Due", help: "When the call's time is up and it is scored against what happened.", primary: true, cell: (row) => <Horizon row={row} />, sortValue: (row) => row.horizon_end };
const outcome: Column<LedgerRow> = { id: "outcome", header: "Result", primary: true, cell: (row) => <Outcome row={row} />, sortValue: (row) => row.status };
const theme: Column<LedgerRow> = {
  id: "theme",
  header: "Theme",
  className: "hidden @min-[66rem]:table-cell",
  cell: (row) =>
    row.theme ? (
      <Link to="/themes/$id" params={{ id: row.theme.id }} search={{}} onClick={(event) => event.stopPropagation()} title={row.theme.title} className="line-clamp-2 max-w-56 min-w-32 hover:underline hover:underline-offset-4">
        <Untrusted>{row.theme.title}</Untrusted>
      </Link>
    ) : (
      <span className="text-muted">none</span>
    ),
};

// The graph around a call opens from its audit drawer, with its rationale and evidence.

/** The full ledger. */
export const LEDGER_COLUMNS: Column<LedgerRow>[] = [call, made, agent, stated, horizon, outcome, theme];
/** A ledger that already belongs to one agent or one theme: no need to repeat it per row. */
export const AGENT_LEDGER_COLUMNS: Column<LedgerRow>[] = [call, made, stated, horizon, outcome];
export const THEME_LEDGER_COLUMNS: Column<LedgerRow>[] = [call, made, agent, stated, horizon, outcome];
