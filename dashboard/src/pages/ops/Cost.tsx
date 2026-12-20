import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { explainError } from "../../api/errors";
import { opsBudgetQuery, opsCostQuery } from "../../api/ops";
import type { CostBy, CostRange, OpsBudgetOut, OpsCostRow } from "../../api/types";
import { formatRelative, formatStamp } from "../../lib/format";
import { useNow } from "../../lib/useNow";
import { CapBar, DataTable, EmptyState, ErrorState, Panel, Segmented, SkeletonRows, Stat, Untrusted, type Column } from "../../ui";
import { Notes, usd, whole } from "./parts";

const route = getRouteApi("/ops");

const RANGES: readonly { value: CostRange; label: string }[] = [
  { value: "today", label: "Today" },
  { value: "7d", label: "7 days" },
  { value: "30d", label: "30 days" },
  { value: "month", label: "This month" },
];
const BY: readonly { value: CostBy; label: string }[] = [
  { value: "agent", label: "Agent" },
  { value: "model", label: "Model" },
  { value: "day", label: "Day" },
  { value: "user", label: "Person" },
];
const BY_HEADER: Record<CostBy, string> = { agent: "Agent", model: "Model", day: "Day (UTC)", user: "Person" };

const STATE: Record<OpsBudgetOut["state"], string> = {
  off: "no daily budget is set",
  ok: "inside the budget",
  warn: "over 80% of the budget",
  over: "the budget is used up",
};

/** The share used, floored: 79.9% is not "80%" while the state still says "inside the
 * budget", and 99.6% is not "100%" before the budget is reached. */
const usedWords = (used: number | null | undefined): string => `${Math.floor(used ?? 0)}%`;

/** Today and this month against the limits that exist (`GET /ops/budget`). */
function Budget() {
  const now = useNow();
  const budget = useQuery(opsBudgetQuery);
  const data = budget.data;
  return (
    <Panel title="Budget" meta={data ? `read ${formatRelative(data.as_of, now)}` : undefined}>
      {budget.isPending && <SkeletonRows rows={2} label="Loading the budget" />}
      {budget.error && <ErrorState compact explanation={explainError(budget.error, "The budget")} onRetry={() => void budget.refetch()} />}
      {data && (
        <div className="flex flex-col gap-gap">
          <dl className="m-0 grid grid-cols-2 gap-x-6 gap-y-3 @min-[48rem]:grid-cols-4">
            <Stat label="Today, all of Sova" sub={data.state === "off" ? STATE.off : `of ${usd(data.budget_usd)}: ${STATE[data.state]}`}>
              {usd(data.today_usd)}
            </Stat>
            <Stat label="This month" sub={`since ${formatStamp(data.month_since)}`}>
              {usd(data.month_usd)}
            </Stat>
            <Stat label="Chat this month" sub={typeof data.chat_month_allowance_usd === "number" ? `of your ${usd(data.chat_month_allowance_usd)} allowance` : "no monthly allowance"}>
              {usd(data.chat_month_usd)}
            </Stat>
            <Stat label="Research you launched today" sub={`of ${data.research_daily_cap} a day`}>
              {data.research_today}
            </Stat>
          </dl>
          {data.state !== "off" && (
            <div className="flex max-w-xl flex-col gap-1">
              <CapBar
                value={data.used_pct ?? 0}
                cap={100}
                scaleMax={Math.max(125, data.used_pct ?? 0)}
                over={data.state === "over"}
                label={`${usedWords(data.used_pct)} of today's ${usd(data.budget_usd)} budget used`}
              />
              <p data-budget className="m-0 text-data text-muted">
                {usedWords(data.used_pct)} of today's budget used. The count starts again at{" "}
                <time dateTime={data.resets_at}>{formatStamp(data.resets_at)}</time> ({formatRelative(data.resets_at, now)}).
              </p>
            </div>
          )}
          {/* What reaching the budget does is the server's own sentence (`hard_stop_effect`),
              written beside the code that enforces it; nothing is added to it here. */}
          {data.hard_stop_effect && (
            <p data-hard-stop className="m-0 max-w-measure text-data text-muted [overflow-wrap:anywhere]">
              {data.hard_stop_effect}
            </p>
          )}
        </div>
      )}
    </Panel>
  );
}

function costColumns(by: CostBy, total: number): Column<OpsCostRow>[] {
  return [
    {
      id: "key",
      header: BY_HEADER[by],
      primary: true,
      sortValue: (row) => row.label,
      cell: (row) => (
        <span className="flex min-w-0 flex-col">
          {/* A person's name or a model id, as stored: isolated like any text we did not write. */}
          <span className="font-ui text-ui [overflow-wrap:anywhere]">
            <Untrusted>{row.label}</Untrusted>
          </span>
          {row.label !== row.key && by !== "user" && <span className="text-muted [overflow-wrap:anywhere]">{row.key}</span>}
        </span>
      ),
    },
    { id: "cost", header: "Cost", primary: true, align: "right", sortValue: (row) => row.cost_usd, cell: (row) => usd(row.cost_usd) },
    {
      id: "share",
      header: "Share",
      primary: true,
      align: "right",
      sortValue: (row) => row.cost_usd,
      cell: (row) => (total > 0 ? `${((row.cost_usd / total) * 100).toFixed(1)}%` : ""),
    },
    { id: "runs", header: "Runs", align: "right", sortValue: (row) => row.runs, cell: (row) => whole(row.runs) },
    { id: "input", header: "Tokens in", align: "right", sortValue: (row) => row.input, cell: (row) => whole(row.input) },
    { id: "output", header: "Tokens out", align: "right", sortValue: (row) => row.output, cell: (row) => whole(row.output) },
    { id: "cache_read", header: "Cache read", align: "right", sortValue: (row) => row.cache_read, cell: (row) => whole(row.cache_read) },
    { id: "cache_write", header: "Cache write", align: "right", sortValue: (row) => row.cache_write, cell: (row) => whole(row.cache_write) },
  ];
}

/**
 * Cost: priced model usage from the recorded runs, at list prices (what `sova cost` prints),
 * for a range and split one way, with the budget above it. The range and the split are in
 * the address.
 */
export default function Cost() {
  const { range = "today", by = "agent" } = route.useSearch();
  const navigate = route.useNavigate();
  const report = useQuery(opsCostQuery(range, by));
  const data = report.data;
  const set = (patch: { range?: CostRange; by?: CostBy }) =>
    void navigate({ search: (previous) => ({ ...previous, ...patch, ...(patch.range === "today" ? { range: undefined } : {}), ...(patch.by === "agent" ? { by: undefined } : {}) }), replace: true });
  return (
    <div className="@container flex flex-col gap-gap">
      <Budget />
      <Panel
        title="Model spend"
        meta={data ? `${usd(data.total_usd)} over ${whole(data.runs)} runs` : undefined}
        flush
      >
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-line px-pad py-1.5">
          <span className="flex flex-wrap items-center gap-2 text-data text-muted">
            Range <Segmented label="Range" value={range} onChange={(value) => set({ range: value })} options={RANGES} />
          </span>
          <span className="flex flex-wrap items-center gap-2 text-data text-muted">
            Split by <Segmented label="Split by" value={by} onChange={(value) => set({ by: value })} options={BY} />
          </span>
        </div>
        {report.isPending && (
          <div className="p-pad">
            <SkeletonRows rows={6} label="Loading the model spend" />
          </div>
        )}
        {report.error && <ErrorState compact explanation={explainError(report.error, "The model spend")} onRetry={() => void report.refetch()} />}
        {data && (
          <>
            <p className="m-0 border-b border-line px-pad py-1 text-data text-muted">
              <time dateTime={data.since}>{formatStamp(data.since)}</time> to <time dateTime={data.until}>{formatStamp(data.until)}</time>, your time.
            </p>
            <DataTable
              label={`Model spend by ${BY_HEADER[by].toLowerCase()}`}
              columns={costColumns(by, data.total_usd)}
              rows={data.rows}
              rowKey={(row) => row.key}
              empty={
                <div className="p-pad">
                  <EmptyState compact title="No model run is recorded in this range">
                    Spend appears here as the worker's agents and chat call a model.
                  </EmptyState>
                </div>
              }
            />
          </>
        )}
      </Panel>
      {data && (
        <Notes
          notes={[
            ...(data.note ? [data.note] : []),
            ...((data.unknown_models ?? []).length > 0 ? [`No list price is known for: ${(data.unknown_models ?? []).join(", ")}. Their runs are priced at the configured default price (SOVA_LLM_DEFAULT_PRICE_*), so their cost here is an estimate.`] : []),
          ]}
        />
      )}
    </div>
  );
}
