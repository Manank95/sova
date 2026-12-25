import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { explainError } from "../api/errors";
import { callFacetsQuery, scoreboardQuery, type LedgerFilters, type ScoreboardFilters } from "../api/intel";
import { formatRelative, formatStamp } from "../lib/format";
import { useNow } from "../lib/useNow";
import { SINCE, type CallsSearch } from "../router";
import { Disclosure, EmptyState, ErrorState, Panel, Segmented, SelectField, SkeletonRows } from "../ui";
import { Ledger } from "./calls/Ledger";
import { LedgerFilterBar } from "./calls/LedgerFilterBar";
import { Scoreboard } from "./calls/Scoreboard";
import { isWithheldNote } from "./calls/scoreWords";
import { Summary } from "./calls/Summary";
import { canControl } from "../shell/controls";
import { useMe } from "../shell/MeContext";
import { DelayNote, IntelFrame, Notes } from "./intel/IntelFrame";
import { facetOptions } from "./shared/facets";
import { FilterBar } from "./shared/FilterBar";

const route = getRouteApi("/calls");

function AsOf({ at }: { at: string }) {
  const now = useNow();
  return <time dateTime={at} title={formatStamp(at)}>{`updated ${formatRelative(at, now)}`}</time>;
}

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
      {data && by !== "skill_version" && <Summary data={data} by={by} />}
      <Panel title="Who is worth listening to" meta={data ? <AsOf at={data.as_of} /> : undefined} hint="Most accurate first. Open a row for the exact figures and its calls." flush>
        <FilterBar
          active={Boolean(search.since || search.market || search.steered)}
          onClear={() => patch({ since: undefined, market: undefined, steered: undefined })}
          moreActive={search.steered ? 1 : 0}
          more={
            notes ? (
              <div className="col-span-full flex flex-wrap items-center gap-x-3 gap-y-2">
                <span className="text-data text-muted">Your notes steer some calls. Count</span>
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
              </div>
            ) : undefined
          }
        >
          <Segmented label="One row per" value={filters.by} onChange={(by) => patch({ by: by === "agent" ? undefined : by, row: undefined })} options={[{ value: "agent", label: "By agent" }, { value: "strategy", label: "By strategy" }, ...(owner ? [{ value: "skill_version" as const, label: "By skill version" }] : [])]} />
          <SelectField label="Calls made in" hideLabel value={search.since ?? "all"} onChange={(since) => patch({ since: since === "all" ? undefined : (since as CallsSearch["since"]) })} options={SINCE_OPTIONS} className="min-w-34 flex-1 sm:w-40 sm:flex-none" />
          <SelectField label="Market" hideLabel value={search.market ?? ""} onChange={(market) => patch({ market: market || undefined })} options={facetOptions(facets?.markets, search.market, "All markets")} className="min-w-34 flex-1 sm:w-44 sm:flex-none" />
        </FilterBar>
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
            <EmptyState compact title="No call was made in this selection">
              Widen the dates or clear the market. A row appears when an agent makes its first prediction.
            </EmptyState>
          </div>
        )}
        {data && data.rows.length > 0 && (
          <Scoreboard data={data} filters={filters} open={search.row} onOpen={(row) => patch({ row })} />
        )}
      </Panel>
      {data && (
        <div className="flex flex-col gap-1">
          <DelayNote until={data.delayed_until} />
          <Notes notes={(data.notes ?? []).filter(isWithheldNote)} />
          <Disclosure summary="How these figures are calculated">
            <Notes notes={[data.reference_note, ...(data.notes ?? []).filter((note) => !isWithheldNote(note))].filter(Boolean)} />
          </Disclosure>
        </div>
      )}
      <Panel title="Every call" meta={search.market ? `newest first, ${search.market} only as chosen above` : "newest first"} hint="Open a call to see why it was made and what became of it." flush>
        <LedgerFilterBar filters={ledger} onChange={patch} onClear={clear} />
        <Ledger filters={ledger} onClear={clear} />
      </Panel>
    </>
  );
}

/** Calls (plan §6.4): is the engine any good. The scoreboard, then the full ledger. */
export default function Calls() {
  return (
    <IntelFrame page="calls" lead="How good each forecaster's predictions turned out, against a coin flip and a simple rule.">
      <Page />
    </IntelFrame>
  );
}
