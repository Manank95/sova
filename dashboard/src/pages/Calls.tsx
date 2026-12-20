import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { explainError } from "../api/errors";
import { callFacetsQuery, scoreboardQuery, type LedgerFilters, type ScoreboardFilters } from "../api/intel";
import { formatStamp } from "../lib/format";
import { SINCE, type CallsSearch } from "../router";
import { EmptyState, ErrorState, Panel, Segmented, SelectField, SkeletonRows } from "../ui";
import { BrierLegend } from "./calls/BrierStrip";
import { Ledger } from "./calls/Ledger";
import { LedgerFilterBar } from "./calls/LedgerFilterBar";
import { Scoreboard } from "./calls/Scoreboard";
import { canControl } from "../shell/controls";
import { useMe } from "../shell/MeContext";
import { DelayNote, IntelFrame, Notes } from "./intel/IntelFrame";
import { facetOptions } from "./shared/facets";

const route = getRouteApi("/calls");

const SINCE_DAYS: Record<(typeof SINCE)[number], number> = { "30d": 30, "90d": 90, "1y": 365 };
const SINCE_OPTIONS = [
  { value: "all", label: "All time" },
  { value: "30d", label: "30 days" },
  { value: "90d", label: "90 days" },
  { value: "1y", label: "1 year" },
] as const;

/** The start of the UTC day that many days back: stable all day, so the query is not re-keyed. */
function sinceIso(preset: CallsSearch["since"]): string | undefined {
  if (!preset) return undefined;
  const day = new Date();
  day.setUTCHours(0, 0, 0, 0);
  day.setUTCDate(day.getUTCDate() - SINCE_DAYS[preset]);
  return day.toISOString();
}

function Page() {
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const patch = (next: Partial<CallsSearch>) => void navigate({ search: (previous) => ({ ...previous, ...next }), replace: true });
  const me = useMe();
  // The split by skill version (M5) is the owner's: anyone else reads by agent.
  const owner = canControl(me);
  const by = search.by === "skill_version" && !owner ? "agent" : (search.by ?? "agent");
  const filters: ScoreboardFilters = { by, since: sinceIso(search.since), market: search.market, steered: search.steered };
  const { data, error, isPending, refetch } = useQuery(scoreboardQuery(filters));
  const ledger: LedgerFilters = { status: search.status, agent: search.agent, strategy: search.strategy, symbol: search.symbol, market: search.market, direction: search.direction, theme: search.theme, steered: search.steered };
  const facets = useQuery(callFacetsQuery).data;
  const clear = () => patch({ status: undefined, agent: undefined, strategy: undefined, symbol: undefined, direction: undefined, theme: undefined, market: undefined, steered: undefined });
  // Owner notes steer some calls (M4): the owner may read the engine's record with or
  // without them. The filter is offered where notes exist.
  const notes = me.is_admin || me.memory === true;

  return (
    <>
      <div className="flex flex-wrap items-end gap-x-4 gap-y-2">
        <Segmented label="One row per" value={filters.by} onChange={(by) => patch({ by: by === "agent" ? undefined : by, row: undefined })} options={[{ value: "agent", label: "By agent" }, { value: "strategy", label: "By strategy" }, ...(owner ? [{ value: "skill_version" as const, label: "By skill version" }] : [])]} />
        <Segmented label="Calls registered in" value={search.since ?? "all"} onChange={(since) => patch({ since: since === "all" ? undefined : since })} options={SINCE_OPTIONS} />
        <SelectField label="Market" value={search.market ?? ""} onChange={(market) => patch({ market: market || undefined })} options={facetOptions(facets?.markets, search.market)} />
        {notes && (
          <Segmented
            label="With owner notes"
            value={search.steered ?? "all"}
            onChange={(steered) => patch({ steered: steered === "all" ? undefined : steered })}
            options={[
              { value: "all", label: "All calls" },
              { value: "none", label: "Without owner notes" },
              { value: "only", label: "With owner notes" },
            ]}
          />
        )}
      </div>
      <Panel title="Scoreboard" meta={data ? `as of ${formatStamp(data.as_of)}` : undefined} flush>
        {isPending && (
          <div className="p-pad">
            <SkeletonRows rows={8} label="Loading the scoreboard" />
          </div>
        )}
        {error && (
          <div className="p-pad">
            <ErrorState compact explanation={explainError(error, "The scoreboard")} onRetry={() => void refetch()} />
          </div>
        )}
        {data && data.rows.length === 0 && (
          <div className="p-pad">
            <EmptyState compact title="No agent has registered a call in this selection">
              Widen the dates or clear the market. A row appears when an agent registers its first prediction.
            </EmptyState>
          </div>
        )}
        {data && data.rows.length > 0 && (
          <>
            <div className="border-b border-line px-pad py-1.5">
              <BrierLegend reference={data.reference_brier} />
            </div>
            <Scoreboard data={data} filters={filters} open={search.row} onOpen={(row) => patch({ row })} />
          </>
        )}
      </Panel>
      {data && (
        <div className="flex flex-col gap-1">
          <DelayNote until={data.delayed_until} />
          <Notes notes={[data.reference_note, ...(data.notes ?? [])]} />
        </div>
      )}
      <Panel title="Ledger" meta="every call, newest first" flush>
        <LedgerFilterBar filters={ledger} onChange={patch} onClear={clear} />
        <Ledger filters={ledger} onClear={clear} />
      </Panel>
    </>
  );
}

/** Calls (plan §6.4): is the engine any good. The scoreboard, then the full ledger. */
export default function Calls() {
  return (
    <IntelFrame page="calls" lead="How each agent's stated probabilities held up against what happened, beside the baselines it has to beat.">
      <Page />
    </IntelFrame>
  );
}
