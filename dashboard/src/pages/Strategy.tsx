import { useQuery } from "@tanstack/react-query";
import { getRouteApi, Link } from "@tanstack/react-router";
import { ApiError } from "../api/client";
import { explainError } from "../api/errors";
import { strategyDetailQuery, strategyPerformanceQuery, strategyPositionsQuery } from "../api/queries";
import type { StrategyTab } from "../router";
import { useMe } from "../shell/MeContext";
import { EmptyState, ErrorState, Panel, Skeleton, SkeletonRows, TabPanel, Tabs } from "../ui";
import { PerformanceView } from "./shared/PerformanceView";
import { PositionsGrid } from "./shared/PositionsGrid";
import { strategyTitle } from "./strategies/strategyName";
import { BacktestsTab } from "./strategy/BacktestsTab";
import { CallsTab } from "./strategy/CallsTab";
import { ConfigTab } from "./strategy/ConfigTab";
import { DecisionsTab } from "./strategy/DecisionsTab";
import { Header } from "./strategy/Header";
import { ReportsTab } from "./strategy/ReportsTab";
import { SpecTab } from "./strategy/SpecTab";

const route = getRouteApi("/strategies/$key");

const TABS: readonly { value: StrategyTab; label: string; section?: string }[] = [
  { value: "performance", label: "Performance" },
  { value: "positions", label: "Positions", section: "positions" },
  { value: "decisions", label: "Decisions", section: "positions" },
  { value: "calls", label: "Calls", section: "calls" },
  { value: "config", label: "Settings" },
  { value: "backtests", label: "Backtests" },
  { value: "spec", label: "How it works" },
  { value: "reports", label: "Reports", section: "reports" },
];

function Performance({ strategy, name }: { strategy: string; name: string }) {
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const range = search.range ?? "3m";
  const result = useQuery(strategyPerformanceQuery(strategy, range));
  return (
    <Panel title="Performance">
      <PerformanceView result={result} name={name} range={range} onRange={(next) => void navigate({ search: (previous) => ({ ...previous, range: next }), replace: true })} />
    </Panel>
  );
}

function Positions({ strategy }: { strategy: string }) {
  const { data, error, isPending, refetch } = useQuery(strategyPositionsQuery(strategy));
  return (
    <Panel title="Positions" meta={data ? String(data.count) : undefined} flush>
      {isPending && (
        <div className="p-pad">
          <SkeletonRows rows={5} label="Loading positions" />
        </div>
      )}
      {error && (
        <div className="p-pad">
          <ErrorState compact explanation={explainError(error, "Positions")} onRetry={() => void refetch()} />
        </div>
      )}
      {data && <PositionsGrid data={data} withStrategy={false} />}
    </Panel>
  );
}

/** One strategy (plan §6.2): header with the owner's controls, then tabs. The tab, the chart
 * range and the decision filter live in the address. */
export default function Strategy() {
  const me = useMe();
  const { key } = route.useParams();
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const { data, error, isPending, refetch } = useQuery(strategyDetailQuery(key));
  const tabs = TABS.filter((tab) => !tab.section || me.sections.includes(tab.section));
  const tab = tabs.some((entry) => entry.value === search.tab) ? search.tab! : "performance";

  if (isPending) {
    return (
      <div role="status" className="flex flex-col gap-gap p-pad">
        <span className="sr-only">Loading {key}</span>
        <Skeleton className="h-20 w-full max-w-lg" />
        <div className="grid grid-cols-2 gap-gap @min-[60rem]:grid-cols-4">
          {[0, 1, 2, 3].map((tile) => (
            <Skeleton key={tile} className="h-32 w-full" />
          ))}
        </div>
        <Skeleton className="h-96 w-full" />
      </div>
    );
  }
  if (error instanceof ApiError && error.status === 404) {
    return (
      <EmptyState title={`There is no strategy called ${key}`} action={<Link to="/strategies" className="text-accent underline underline-offset-2">See all strategies</Link>}>
        The key may be misspelled, or the strategy was removed.
      </EmptyState>
    );
  }
  if (error) return <ErrorState explanation={explainError(error, "This strategy")} onRetry={() => void refetch()} />;

  return (
    <div className="flex flex-col gap-gap p-pad">
      <Header detail={data} />
      <Tabs label={`${key} sections`} value={tab} onValueChange={(value) => void navigate({ search: (previous) => ({ ...previous, tab: value as StrategyTab }) })} tabs={tabs}>
        <TabPanel value="performance">
          <Performance strategy={key} name={strategyTitle(data.name, data.key)} />
        </TabPanel>
        <TabPanel value="positions">
          <Positions strategy={key} />
        </TabPanel>
        <TabPanel value="decisions">
          <DecisionsTab strategy={key} status={search.status} onStatus={(status) => void navigate({ search: (previous) => ({ ...previous, status }), replace: true })} />
        </TabPanel>
        <TabPanel value="calls">
          <CallsTab strategy={key} />
        </TabPanel>
        <TabPanel value="config">
          <ConfigTab strategy={key} />
        </TabPanel>
        <TabPanel value="backtests">
          <BacktestsTab strategy={key} />
        </TabPanel>
        <TabPanel value="spec">
          <SpecTab strategy={key} available={data.spec_available ?? false} />
        </TabPanel>
        <TabPanel value="reports">{tab === "reports" && <ReportsTab strategy={key} />}</TabPanel>
      </Tabs>
    </div>
  );
}
