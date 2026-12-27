import { useQuery, type UseQueryResult } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { explainError } from "../../api/errors";
import { portfolioEquityQuery, portfolioSummaryQuery, treemapQuery } from "../../api/queries";
import type { ExposureBy, Performance, PortfolioSummary, RangeKey, TreemapNode } from "../../api/types";
import { formatAmount, formatPct } from "../../lib/format";
import { useChainParam } from "../../shell/audit/chainRef";
import { useMe } from "../../shell/MeContext";
import { BarList, Button, Disclosure, Donut, EmptyState, ErrorState, Icon, Legend, MoneyText, Panel, Pct, Skeleton, SkeletonRows, Sparkline, StackedBar, Stat, StatTile, TileRow, type Part } from "../../ui";
import { Treemap, type TreemapDatum } from "../../ui/Treemap";
import { PerformanceView } from "../shared/PerformanceView";
import { Exposure } from "./Exposure";
import { useStrategyName } from "./names";

/** The book as three shares of its value. Free cash is what the other two leave. */
function shares(data: PortfolioSummary): Part[] | null {
  if (typeof data.deployed_pct !== "number") return null;
  const reserve = data.reserve_pct ?? 0;
  const parts: Part[] = [
    { key: "invested", label: "Invested", value: data.deployed_pct, figure: formatPct(data.deployed_pct, 1), colour: "var(--sv-accent)" },
    { key: "free", label: "Free cash", value: Math.max(0, 100 - data.deployed_pct - reserve), figure: formatPct(Math.max(0, 100 - data.deployed_pct - reserve), 1), colour: "color-mix(in oklab, var(--sv-accent) 35%, var(--sv-surface))" },
  ];
  if (reserve > 0) parts.push({ key: "reserve", label: "Reserve", value: reserve, figure: formatPct(reserve, 1), colour: "var(--sv-line)" });
  return parts;
}

function Summary({ curve }: { curve?: readonly number[] }) {
  const { data, error, isPending, refetch } = useQuery(portfolioSummaryQuery);
  if (isPending) {
    return (
      <div role="status" className="grid grid-cols-2 gap-gap lg:grid-cols-5">
        <span className="sr-only">Loading the portfolio summary</span>
        {Array.from({ length: 5 }, (_, index) => (
          <Skeleton key={index} className="h-28 w-full" />
        ))}
      </div>
    );
  }
  if (error) {
    return (
      <div className="rounded-panel border border-line bg-surface p-pad">
        <ErrorState compact explanation={explainError(error, "The portfolio summary")} onRetry={() => void refetch()} />
      </div>
    );
  }
  const parts = shares(data);
  return (
    <section aria-label="Portfolio summary" className="flex flex-col gap-2">
      <TileRow label="Key figures">
        <StatTile label="Equity" sub={<><MoneyText value={data.day_pnl} signed /> <Pct value={data.day_pnl_pct} signed /> today</>} chart={curve && curve.length > 1 && <span className="block [&>svg]:h-auto [&>svg]:max-w-full"><Sparkline label="Return over the chosen range" values={curve} width={176} height={28} /></span>}>
          <MoneyText value={data.equity} roll />
        </StatTile>
        <StatTile label="Total return" sub={data.benchmark ? <>{data.benchmark.symbol} <Pct value={data.benchmark.return_pct} signed /> since the start</> : "since the start"}>
          <Pct value={data.total_return_pct} signed />
        </StatTile>
        <StatTile label="Invested" sub={<><MoneyText value={data.deployed} /> of <MoneyText value={data.deployable} /> available</>} chart={parts && <StackedBar label={`Invested ${formatPct(data.deployed_pct ?? 0, 1)} of the book`} parts={parts.slice(0, 1)} total={100} legend={false} />}>
          <Pct value={data.deployed_pct} digits={1} />
        </StatTile>
        <StatTile label="Cash" sub={<><MoneyText value={data.cash_free} /> free to invest</>}>
          <MoneyText value={data.cash} />
        </StatTile>
        {data.positions_open !== null && <StatTile label="Open positions" sub={`${data.strategies_trading} strategies trading`}>{data.positions_open}</StatTile>}
      </TileRow>
      <Disclosure summary="Profit or loss, fees and reserve">
        <dl className="m-0 flex flex-wrap gap-x-12 gap-y-3 pb-2">
          <Stat label="Total profit or loss">
            <MoneyText value={data.total_pnl} signed />
          </Stat>
          <Stat label="Realised">
            <MoneyText value={data.realized} signed />
          </Stat>
          <Stat label="Not yet realised">
            <MoneyText value={data.unrealized} signed />
          </Stat>
          <Stat label="Fees paid when buying" sub="since the start; selling fees are in the realised result">
            <MoneyText value={data.fees} digits={2} />
          </Stat>
          <Stat label="Reserve" sub={typeof data.reserve_pct === "number" ? `${formatPct(data.reserve_pct, 1)} of the book` : undefined}>
            <MoneyText value={data.reserve} />
          </Stat>
          <Stat label="Free cash, after the reserve">
            <MoneyText value={data.cash_free} />
          </Stat>
          <Stat label="Starting capital">
            <MoneyText value={data.initial_capital} />
          </Stat>
        </dl>
      </Disclosure>
      {(data.notes ?? []).length > 0 && (
        <ul className="m-0 flex list-none flex-col gap-1 p-0 text-data text-muted">
          {(data.notes ?? []).map((note) => (
            <li key={note} className="flex items-start gap-1.5">
              <Icon name="info" size={14} className="mt-0.5 shrink-0 text-info" />
              {note}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** Invested, free cash and the reserve as one ring, and the invested part by currency. */
function Split() {
  const { data, error, isPending, refetch } = useQuery(portfolioSummaryQuery);
  const parts = data ? shares(data) : null;
  const money = data ? { invested: data.deployed, free: data.cash_free, reserve: data.reserve } : null;
  const currencies = (data?.by_currency ?? []).filter((entry) => (entry.pct ?? 0) > 0);
  return (
    <Panel title="Where the money is">
      {isPending && <SkeletonRows rows={4} label="Loading the split of the book" />}
      {error && <ErrorState compact explanation={explainError(error, "The split of the book")} onRetry={() => void refetch()} />}
      {data && !parts && <EmptyState compact title="The split is not available">The summary did not include the invested share.</EmptyState>}
      {data && parts && money && (
        <div className="flex flex-col gap-6">
          <div className="flex flex-wrap items-center gap-6">
            <Donut label={parts.map((part) => `${part.label} ${formatPct(part.value, 1)}`).join(", ")} parts={parts} total={100}>
              <span className="font-data text-title font-semibold">{formatPct(data.deployed_pct ?? 0, 1)}</span>
              <span className="text-data text-muted">invested</span>
            </Donut>
            <div className="min-w-36 flex-1">
              <Legend column parts={parts.map((part) => ({ ...part, figure: <MoneyText value={money[part.key as keyof typeof money]} /> }))} />
            </div>
          </div>
          {currencies.length > 0 && (
            <div>
              <h3 className="m-0 mb-2.5 text-data font-normal text-muted">Invested, by currency</h3>
              <StackedBar
                label={`Invested by currency: ${currencies.map((entry) => `${entry.currency} ${formatPct(entry.pct ?? 0, 1)} of the book`).join(", ")}`}
                parts={currencies.map((entry, index) => ({ key: entry.currency, colour: entry.currency === data.base_currency ? "var(--sv-accent)" : index < 2 ? "var(--sv-muted)" : undefined, label: entry.currency, value: entry.pct ?? 0, figure: <><MoneyText value={entry.exposure} /> <span className="text-muted">{formatPct(entry.pct ?? 0, 1)}</span></> }))}
              />
            </div>
          )}
        </div>
      )}
    </Panel>
  );
}

function datum(node: TreemapNode, nameOf: (key: string) => string): TreemapDatum {
  const value = node.value.amount === null ? "" : `${formatAmount(Number(node.value.amount), node.value.currency)}, `;
  const share = typeof node.weight_pct === "number" ? `${formatPct(node.weight_pct, 2)} of equity` : "";
  const moved = typeof node.return_pct === "number" ? `, price ${node.return_pct >= 0 ? "up" : "down"} ${formatPct(node.return_pct, 2)}` : "";
  return {
    id: `${node.kind}:${node.id}`,
    label: node.kind === "strategy" ? nameOf(node.id) : node.label,
    weight: node.weight_pct,
    change: node.return_pct,
    detail: `${value}${share}${moved}`,
    children: (node.children ?? []).map((child) => datum(child, nameOf)),
  };
}

const IDLE = new Set<TreemapNode["kind"]>(["cash", "reserve"]);
const leavesOf = (node: TreemapNode): TreemapNode[] => (node.kind === "position" ? [node] : (node.children ?? []).flatMap(leavesOf));

/** What is held, drawn to size and tinted by its price change. */
function Holdings({ onPositions }: { onPositions?: () => void }) {
  const chain = useChainParam();
  const navigate = useNavigate();
  const nameOf = useStrategyName();
  const { data, error, isPending, refetch } = useQuery(treemapQuery);
  const summary = useQuery(portfolioSummaryQuery);
  // Cash and the reserve are most of a young book; drawn to scale they leave the positions
  // unreadable. The ring above has them and the map shows what is invested.
  const deployed = (data?.children ?? []).filter((node) => !IDLE.has(node.kind) && (node.weight_pct ?? 0) > 0);
  return (
    <Panel
      title="Positions by size"
      meta={typeof summary.data?.deployed_pct === "number" ? `${formatPct(summary.data.deployed_pct, 1)} of equity` : undefined}
      hint="A bigger tile is a bigger position. Green is up on the price paid, red is down."
      actions={onPositions && <Button onClick={onPositions}>All positions</Button>}
    >
      {isPending && <SkeletonRows rows={5} label="Loading the capital map" />}
      {error && <ErrorState compact explanation={explainError(error, "The capital map")} onRetry={() => void refetch()} />}
      {data && deployed.length === 0 && (
        <EmptyState compact title="Nothing is invested">
          The map fills in once a strategy holds a position.
        </EmptyState>
      )}
      {data && deployed.length > 0 && (
        <>
          <Treemap
            root={{ ...datum(data, nameOf), children: deployed.map((node) => datum(node, nameOf)) }}
            label="Deployed capital by strategy, market and position"
            selectable={(leaf) => leaf.id.startsWith("position:")}
            onSelect={(leaf) => chain.open("position", leaf.id.slice("position:".length))}
          />
          <ul aria-label="Strategies in the map" className="m-0 mt-3 flex list-none flex-wrap gap-x-5 gap-y-1 p-0 text-data">
            {deployed.map((node) => (
              <li key={node.id}>
                <button type="button" onClick={() => void navigate({ to: "/strategies/$key", params: { key: node.id } })} className="underline decoration-line underline-offset-4 hover:decoration-text">
                  {nameOf(node.id)}
                </button>{" "}
                <span className="font-data text-muted">{formatPct(node.weight_pct ?? 0, 1)}</span>
              </li>
            ))}
          </ul>
        </>
      )}
    </Panel>
  );
}

/** The positions furthest from the price paid, either way. */
function Movers() {
  const chain = useChainParam();
  const { data, error, isPending, refetch } = useQuery(treemapQuery);
  const held = (data ? leavesOf(data) : []).filter((node) => typeof node.return_pct === "number");
  if (isPending || error) {
    return (
      <Panel title="Best and worst positions" className="flex-1">
        {error ? <ErrorState compact explanation={explainError(error, "The positions")} onRetry={() => void refetch()} /> : <SkeletonRows rows={5} label="Loading the best and worst positions" />}
      </Panel>
    );
  }
  if (held.length === 0) return null;
  const ranked = [...held].sort((a, b) => (b.return_pct ?? 0) - (a.return_pct ?? 0));
  const ends = ranked.length <= 8 ? ranked : [...ranked.slice(0, 4), ...ranked.slice(-4)];
  return (
    <Panel title="Best and worst positions" hint="Price change since we bought." className="flex-1">
      <BarList
        diverging
        label="Best and worst positions by price change"
        items={ends.map((node) => ({
          key: node.id,
          label: (
            <button type="button" onClick={() => chain.open("position", node.id)} className="underline decoration-line underline-offset-4 hover:decoration-text">
              {node.label}
            </button>
          ),
          value: node.return_pct ?? 0,
          figure: <Pct value={node.return_pct} signed digits={1} />,
        }))}
      />
    </Panel>
  );
}

interface OverviewProps {
  range: RangeKey;
  onRange: (range: RangeKey) => void;
  by: ExposureBy;
  onBy: (by: ExposureBy) => void;
  /** Opens the positions tab; absent for someone who may not see positions. */
  onPositions?: () => void;
}

function Equity({ result, range, onRange }: Pick<OverviewProps, "range" | "onRange"> & { result: UseQueryResult<Performance> }) {
  const benchmark = result.data?.benchmark;
  return (
    <Panel title={benchmark ? `Return against ${benchmark}` : "Return"} className="min-w-0 xl:col-span-8">
      <PerformanceView result={result} name="Equity" range={range} onRange={onRange} />
    </Panel>
  );
}

/** The book at a glance: the figures, how it has done, where the money is, exposure against
 * the limits, and what is held. */
export function Overview({ range, onRange, by, onBy, onPositions }: OverviewProps) {
  const me = useMe();
  const performance = me.sections.includes("performance");
  const equity = useQuery({ ...portfolioEquityQuery(range), enabled: performance });
  return (
    <div className="flex animate-rise-in flex-col gap-gap">
      <Summary curve={equity.data?.points.flatMap((point) => (point.rebased_pct === null ? [] : [point.rebased_pct]))} />
      <div className="grid items-stretch gap-gap xl:grid-cols-12">
        {performance && <Equity result={equity} range={range} onRange={onRange} />}
        <div className={performance ? "flex min-w-0 flex-col gap-gap xl:col-span-4" : "grid min-w-0 items-start gap-gap lg:grid-cols-2 xl:col-span-12"}>
          <Split />
          <Movers />
        </div>
      </div>
      <div className="grid items-start gap-gap xl:grid-cols-12">
        <div className="min-w-0 xl:col-span-5">
          <Exposure by={by} onBy={onBy} />
        </div>
        <div className="min-w-0 xl:col-span-7">
          <Holdings onPositions={onPositions} />
        </div>
      </div>
    </div>
  );
}
