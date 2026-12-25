import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { explainError } from "../api/errors";
import { portfolioPositionsQuery, strategiesQuery } from "../api/queries";
import type { PortfolioSearch, PortfolioTab } from "../router";
import { canControl } from "../shell/controls";
import { useMe } from "../shell/MeContext";
import { EmptyState, ErrorState, PageHeader, Panel, Segmented, SkeletonRows, TabPanel, Tabs } from "../ui";
import { Allocation } from "./portfolio/Allocation";
import { Blotter } from "./portfolio/Blotter";
import { useStrategyName } from "./portfolio/names";
import { Overview } from "./portfolio/Overview";
import { RiskLimits } from "./portfolio/RiskLimits";
import { PositionsGrid } from "./shared/PositionsGrid";

const route = getRouteApi("/portfolio");

const GROUPS = [
  { value: "strategy", label: "Strategy" },
  { value: "market", label: "Market" },
  { value: "currency", label: "Currency" },
] as const;

function Positions({ group, onGroup }: { group: NonNullable<PortfolioSearch["group"]>; onGroup: (group: NonNullable<PortfolioSearch["group"]>) => void }) {
  const nameOf = useStrategyName();
  const { data, error, isPending, refetch } = useQuery(portfolioPositionsQuery(group));
  return (
    <Panel title="Open positions" meta={data ? String(data.count) : undefined} hint="Select a row to see why we hold it; the arrow shows quantity, fees and the first purchase." actions={<Segmented label="Group by" value={group} onChange={onGroup} options={GROUPS} />} flush>
      {isPending && (
        <div className="p-pad">
          <SkeletonRows rows={8} label="Loading positions" />
        </div>
      )}
      {error && (
        <div className="p-pad">
          <ErrorState compact explanation={explainError(error, "Positions")} onRetry={() => void refetch()} />
        </div>
      )}
      {data && <PositionsGrid data={data} withStrategy={group !== "strategy"} nameOf={nameOf} />}
    </Panel>
  );
}

/** What we hold, where the risk is, how capital is split (plan §6.3). The tab and every
 * choice inside it live in the address. */
export default function Portfolio() {
  const me = useMe();
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const set = (patch: PortfolioSearch, replace = true) => void navigate({ search: (previous) => ({ ...previous, ...patch }), replace });
  const positions = me.sections.includes("positions");
  const owner = canControl(me);
  const board = useQuery({ ...strategiesQuery, enabled: positions && me.sections.includes("performance") });

  if (!me.sections.includes("portfolio")) {
    return (
      <EmptyState title="The portfolio is not part of your access">
        It shows holdings and capital, which the owner has not shared with this account.
      </EmptyState>
    );
  }

  const tabs: { value: PortfolioTab; label: string }[] = [
    { value: "overview", label: "Overview" },
    ...(positions ? [{ value: "positions" as const, label: "Positions" }] : []),
    { value: "allocation", label: "Allocation" },
    ...(positions ? [{ value: "blotter" as const, label: "Orders and fills" }] : []),
    ...(owner ? [{ value: "limits" as const, label: "Risk limits" }] : []),
  ];
  const tab = tabs.some((entry) => entry.value === search.tab) ? search.tab! : "overview";

  return (
    <div className="flex flex-col gap-gap p-pad">
      <PageHeader title="Portfolio" lead="What the paper book holds, how it has done, and how its money is divided." />
      <Tabs label="Portfolio sections" value={tab} onValueChange={(value) => set({ tab: value as PortfolioTab }, false)} tabs={tabs}>
        <TabPanel value="overview">
          <Overview range={search.range ?? "3m"} onRange={(range) => set({ range })} by={search.by ?? "strategy"} onBy={(by) => set({ by })} onPositions={positions ? () => set({ tab: "positions" }, false) : undefined} />
        </TabPanel>
        <TabPanel value="positions">
          <Positions group={search.group ?? "strategy"} onGroup={(group) => set({ group })} />
        </TabPanel>
        <TabPanel value="allocation">
          <Allocation />
        </TabPanel>
        <TabPanel value="blotter">
          <Blotter
            kind={search.blotter ?? "orders"}
            filters={{ strategy: search.strategy, symbol: search.symbol, status: search.status }}
            strategies={board.data ?? []}
            onKind={(blotter) => set({ blotter })}
            onFilters={(filters) => set({ strategy: filters.strategy, symbol: filters.symbol, status: filters.status })}
          />
        </TabPanel>
        <TabPanel value="limits">
          <RiskLimits />
        </TabPanel>
      </Tabs>
    </div>
  );
}
