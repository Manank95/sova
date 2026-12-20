import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { explainError } from "../../api/errors";
import { portfolioEquityQuery, portfolioSummaryQuery, treemapQuery } from "../../api/queries";
import type { ExposureBy, RangeKey, TreemapNode } from "../../api/types";
import { formatAmount, formatPct } from "../../lib/format";
import { useChainParam } from "../../shell/audit/chainRef";
import { useMe } from "../../shell/MeContext";
import { EmptyState, ErrorState, Icon, MoneyText, Panel, Pct, Skeleton, SkeletonRows, Stat } from "../../ui";
import { Treemap, type TreemapDatum } from "../../ui/Treemap";
import { PerformanceView } from "../shared/PerformanceView";
import { Exposure } from "./Exposure";

function Summary() {
  const { data, error, isPending, refetch } = useQuery(portfolioSummaryQuery);
  if (isPending) {
    return (
      <div role="status" className="rounded-panel border border-line bg-surface p-pad">
        <span className="sr-only">Loading the portfolio summary</span>
        <Skeleton className="h-10 w-full" />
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
  const foreign = data.by_currency.filter((entry) => entry.currency !== data.base_currency);
  return (
    <section aria-label="Portfolio summary" className="rounded-panel border border-line bg-surface">
      <dl className="m-0 grid grid-cols-2 gap-x-8 gap-y-3 p-pad sm:flex sm:flex-wrap">
        <Stat label="Equity" sub={<><MoneyText value={data.day_pnl} signed /> <Pct value={data.day_pnl_pct} signed /> today</>}>
          <MoneyText value={data.equity} />
        </Stat>
        <Stat label="Total P&L" sub={data.benchmark ? <>{data.benchmark.symbol} <Pct value={data.benchmark.return_pct} signed /></> : "no benchmark"}>
          <MoneyText value={data.total_pnl} signed /> <Pct value={data.total_return_pct} signed />
        </Stat>
        <Stat label="Realised" sub={<>unrealised <MoneyText value={data.unrealized} signed /></>}>
          <MoneyText value={data.realized} signed />
        </Stat>
        <Stat label="Deployed" sub={<>of <MoneyText value={data.deployable} /> deployable</>}>
          <MoneyText value={data.deployed} /> <Pct value={data.deployed_pct} digits={1} />
        </Stat>
        <Stat label="Cash" sub={<>of which reserve <MoneyText value={data.reserve} />{typeof data.reserve_pct === "number" && `, ${formatPct(data.reserve_pct, 1)}`}</>}>
          <MoneyText value={data.cash} />
        </Stat>
        <Stat label="Free cash, after the reserve">
          <MoneyText value={data.cash_free} />
        </Stat>
        <Stat label="Fees paid">
          <MoneyText value={data.fees} digits={2} />
        </Stat>
        {data.positions_open !== null && <Stat label="Open positions" sub={`${data.strategies_trading} strategies trading`}>{data.positions_open}</Stat>}
        {foreign.map((entry) => (
          <Stat key={entry.currency} label={`${entry.currency} exposure`} sub={<>≈ <MoneyText value={entry.exposure_base} />{typeof entry.pct === "number" && `, ${formatPct(entry.pct, 1)} of equity`}</>}>
            <MoneyText value={entry.exposure} />
          </Stat>
        ))}
      </dl>
      {(data.notes ?? []).length > 0 && (
        <ul className="m-0 flex list-none flex-col gap-1 border-t border-line p-pad text-ui">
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

function datum(node: TreemapNode): TreemapDatum {
  const value = node.value.amount === null ? "" : `${formatAmount(Number(node.value.amount), node.value.currency)}, `;
  const share = typeof node.weight_pct === "number" ? `${formatPct(node.weight_pct, 2)} of equity` : "";
  const moved = typeof node.return_pct === "number" ? `, price ${node.return_pct >= 0 ? "up" : "down"} ${formatPct(node.return_pct, 2)}` : "";
  return {
    id: `${node.kind}:${node.id}`,
    label: node.label,
    weight: node.weight_pct,
    change: node.return_pct,
    detail: `${value}${share}${moved}`,
    children: (node.children ?? []).map(datum),
  };
}

const IDLE = new Set<TreemapNode["kind"]>(["cash", "reserve"]);

function Capital() {
  const chain = useChainParam();
  const navigate = useNavigate();
  const { data, error, isPending, refetch } = useQuery(treemapQuery);
  const summary = useQuery(portfolioSummaryQuery);
  // Cash and the reserve are most of a young book; drawn to scale they leave the positions
  // unreadable. They are stated in words and the map shows what is deployed.
  const deployed = (data?.children ?? []).filter((node) => !IDLE.has(node.kind) && (node.weight_pct ?? 0) > 0);
  return (
    <Panel title="Where the deployed capital is" meta={typeof summary.data?.deployed_pct === "number" ? `${formatPct(summary.data.deployed_pct, 1)} of equity` : undefined}>
      {isPending && <SkeletonRows rows={5} label="Loading the capital map" />}
      {error && <ErrorState compact explanation={explainError(error, "The capital map")} onRetry={() => void refetch()} />}
      {data && deployed.length === 0 && (
        <EmptyState compact title="Nothing is deployed">
          The map fills in once a strategy holds a position.
        </EmptyState>
      )}
      {data && deployed.length > 0 && (
        <Treemap
          root={{ ...datum(data), children: deployed.map(datum) }}
          label="Deployed capital by strategy, market and position"
          selectable={(leaf) => leaf.id.startsWith("position:")}
          onSelect={(leaf) => chain.open("position", leaf.id.slice("position:".length))}
        />
      )}
      {data && (
        <p className="m-0 mt-2 text-data text-muted">
          Area is share of equity; the tint is each position's price return, stronger with size. Select a position to see why we hold it.
          {summary.data && (
            <span>
              {" "}
              Not drawn: Cash <MoneyText value={summary.data.cash} className="text-text" />, of which Free cash, after the reserve <MoneyText value={summary.data.cash_free} className="text-text" />.
            </span>
          )}
        </p>
      )}
      {data && deployed.length > 0 && (
        <ul aria-label="Strategies in the map" className="m-0 mt-1 flex list-none flex-wrap gap-x-4 gap-y-0.5 p-0 text-data">
          {deployed.map((node) => (
            <li key={node.id}>
              <button type="button" onClick={() => void navigate({ to: "/strategies/$key", params: { key: node.id } })} className="text-accent underline underline-offset-2">
                {node.label}
              </button>{" "}
              <span className="text-muted">{formatPct(node.weight_pct ?? 0, 1)}</span>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}

interface OverviewProps {
  range: RangeKey;
  onRange: (range: RangeKey) => void;
  by: ExposureBy;
  onBy: (by: ExposureBy) => void;
}

function Equity({ range, onRange }: Pick<OverviewProps, "range" | "onRange">) {
  const result = useQuery(portfolioEquityQuery(range));
  return (
    <Panel title="Equity against the benchmark">
      <PerformanceView result={result} name="Equity" range={range} onRange={onRange} />
    </Panel>
  );
}

/** The book at a glance: the figures, the equity curve, exposure against the caps, and where
 * the capital sits. */
export function Overview({ range, onRange, by, onBy }: OverviewProps) {
  const me = useMe();
  return (
    <div className="flex flex-col gap-gap">
      <Summary />
      {me.sections.includes("performance") && <Equity range={range} onRange={onRange} />}
      <div className="grid items-start gap-gap xl:grid-cols-2">
        <Exposure by={by} onBy={onBy} />
        <Capital />
      </div>
    </div>
  );
}
