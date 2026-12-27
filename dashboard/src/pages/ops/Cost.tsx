import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { explainError } from "../../api/errors";
import { opsBudgetQuery, opsCostQuery } from "../../api/ops";
import type { CostBy, CostRange, OpsBudgetOut, OpsCostOut, OpsCostRow } from "../../api/types";
import { formatRelative, formatStamp } from "../../lib/format";
import { useNow } from "../../lib/useNow";
import { CapBar, DataTable, Disclosure, EmptyState, ErrorState, Panel, Segmented, SkeletonRows, Stat, StatTile, TileRow, Untrusted, type Column } from "../../ui";
import { DayColumns, type DayValue } from "./DayColumns";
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

const DAY_MS = 86_400_000;
/** The budget month starts at midnight UTC: in local time that can be the day before. */
const monthStart = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", timeZone: "UTC" });

/** Every day of the read in order; a day with no model run is a zero, not a gap. */
function everyDay(data: OpsCostOut): DayValue[] {
  const byDay = new Map(data.rows.map((row) => [row.key, row]));
  const out: DayValue[] = [];
  const last = Date.parse(data.until);
  for (let at = Date.parse(`${data.since.slice(0, 10)}T00:00:00Z`); at <= last && out.length < 62; at += DAY_MS) {
    const day = new Date(at).toISOString().slice(0, 10);
    const row = byDay.get(day);
    out.push({ day, value: row?.cost_usd ?? 0, note: row ? `${whole(row.runs)} ${row.runs === 1 ? "run" : "runs"}` : "no model run" });
  }
  return out;
}

/** The last thirty days, a column each, against the daily budget. */
function Trend({ budget }: { budget: OpsBudgetOut | undefined }) {
  const report = useQuery(opsCostQuery("30d", "day"));
  const data = report.data;
  const days = data ? everyDay(data) : [];
  const limit = budget && budget.state !== "off" ? budget.budget_usd : null;
  return (
    <Panel title="Model spend per day" meta="last 30 days, UTC days" className="xl:col-span-8">
      {report.isPending && <SkeletonRows rows={5} label="Loading the daily spend" />}
      {report.error && <ErrorState compact explanation={explainError(report.error, "The daily spend")} onRetry={() => void report.refetch()} />}
      {data && (
        <DayColumns
          label={`Model spend per day over ${days.length} days: ${usd(data.total_usd)} in total, ${usd(Math.max(0, ...days.map((day) => day.value)))} on the highest day${typeof limit === "number" ? `, against a budget of ${usd(limit)} a day` : ""}`}
          days={days}
          format={usd}
          limit={limit}
          limitLabel={typeof limit === "number" ? `daily budget ${usd(limit)}` : undefined}
          summary={`${usd(data.total_usd)} in total, ${usd(data.total_usd / Math.max(1, days.length))} a day on average`}
        />
      )}
    </Panel>
  );
}

/** Today against the limits that exist (`GET /ops/budget`). */
function Budget() {
  const now = useNow();
  const budget = useQuery(opsBudgetQuery);
  const data = budget.data;
  return (
    <>
      {budget.isPending && <SkeletonRows rows={2} label="Loading the budget" />}
      {budget.error && <ErrorState compact explanation={explainError(budget.error, "The budget")} onRetry={() => void budget.refetch()} />}
      {data && (
        <TileRow label="Budget">
          <StatTile label="Today, all of Sova" sub={data.state === "off" ? STATE.off : `of ${usd(data.budget_usd)}: ${STATE[data.state]}`}>
            {usd(data.today_usd)}
          </StatTile>
          <StatTile label="This month" sub={`since ${monthStart.format(new Date(data.month_since))}`}>
            {usd(data.month_usd)}
          </StatTile>
          <StatTile label="Chat this month" sub={typeof data.chat_month_allowance_usd === "number" ? `of your ${usd(data.chat_month_allowance_usd)} allowance` : "no monthly allowance"}>
            {usd(data.chat_month_usd)}
          </StatTile>
          <StatTile label="Research you launched today" sub={`of ${data.research_daily_cap} a day`}>
            {data.research_today}
          </StatTile>
        </TileRow>
      )}
      <div className="grid items-stretch gap-gap xl:grid-cols-12">
        <Trend budget={data} />
        <Panel title="Today's budget" className="xl:col-span-4">
          {data && data.state !== "off" ? (
            <div className="flex flex-col gap-4">
              <div className="flex flex-col gap-2">
                <p className="m-0">
                  <span className="font-data text-figure font-semibold">{usedWords(data.used_pct)}</span> <span className="text-muted">used</span>
                </p>
                <CapBar
                  value={data.used_pct ?? 0}
                  cap={100}
                  scaleMax={Math.max(100, data.used_pct ?? 0)}
                  over={data.state === "over"}
                  label={`${usedWords(data.used_pct)} of today's ${usd(data.budget_usd)} budget used`}
                />
                <p data-budget className="m-0 text-data text-muted">
                  {usedWords(data.used_pct)} of today's budget used. It starts again{" "}
                  <time dateTime={data.resets_at} title={`${formatStamp(data.resets_at)} your time`}>
                    {formatRelative(data.resets_at, now)}
                  </time>
                  .
                </p>
              </div>
              {/* What reaching the budget does is the server's own sentence (`hard_stop_effect`),
                  written beside the code that enforces it; nothing is added to it here. */}
              {data.hard_stop_effect && (
                <Disclosure summary="What happens when it is used up">
                  <p data-hard-stop className="m-0 text-data text-muted [overflow-wrap:anywhere]">
                    {data.hard_stop_effect}
                  </p>
                </Disclosure>
              )}
            </div>
          ) : (
            <p className="m-0 text-ui text-muted">{data ? "No daily budget is set, so nothing stops the model spend." : "The budget is shown here once it is read."}</p>
          )}
        </Panel>
      </div>
    </>
  );
}

function costColumns(by: CostBy, total: number, max: number): Column<OpsCostRow>[] {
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
      header: "Share of the total",
      primary: true,
      width: "w-64",
      sortValue: (row) => row.cost_usd,
      cell: (row) => {
        if (total <= 0) return "";
        const share = `${((row.cost_usd / total) * 100).toFixed(1)}%`;
        return (
          <span className="flex items-center gap-3">
            <span className="w-32">
              <CapBar value={row.cost_usd} cap={null} scaleMax={max} label={`${share} of the total`} />
            </span>
            {share}
          </span>
        );
      },
    },
    { id: "runs", header: "Runs", align: "right", sortValue: (row) => row.runs, cell: (row) => whole(row.runs) },
    { id: "input", header: "Tokens read", align: "right", sortValue: (row) => row.input, cell: (row) => whole(row.input) },
    { id: "output", header: "Tokens written", align: "right", sortValue: (row) => row.output, cell: (row) => whole(row.output) },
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
    <div className="flex animate-rise-in flex-col gap-gap">
      <Budget />
      <Panel
        title="Where the spend goes"
        meta={data ? `${usd(data.total_usd)} over ${whole(data.runs)} ${data.runs === 1 ? "run" : "runs"}` : undefined}
        flush
      >
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-line px-pad py-item">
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
            <p className="m-0 border-b border-line px-pad py-item text-data text-muted">
              <time dateTime={data.since}>{formatStamp(data.since)}</time> to <time dateTime={data.until}>{formatStamp(data.until)}</time>, your time.
            </p>
            <DataTable
              label={`Model spend by ${BY_HEADER[by].toLowerCase()}`}
              columns={costColumns(by, data.total_usd, Math.max(1e-9, ...data.rows.map((row) => row.cost_usd)))}
              rows={data.rows}
              rowKey={(row) => row.key}
              expandLabel="cached tokens"
              expand={(row) => (
                <dl className="m-0 flex flex-wrap gap-x-10 gap-y-3">
                  <Stat label="Tokens read from the cache">{whole(row.cache_read)}</Stat>
                  <Stat label="Tokens written to the cache">{whole(row.cache_write)}</Stat>
                </dl>
              )}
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
