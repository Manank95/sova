import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { explainError } from "../api/errors";
import { strategiesQuery } from "../api/queries";
import type { StrategyRow } from "../api/types";
import { humanize } from "../lib/format";
import { canControl } from "../shell/controls";
import { useMe } from "../shell/MeContext";
import { EmptyState, ErrorState, PageHeader, Panel, SelectField, SkeletonRows, TextField } from "../ui";
import { StrategyTable } from "./strategies/board";
import { ManualLine } from "./strategies/ManualLine";
import { statusLook } from "./strategies/strategyStatus";

const route = getRouteApi("/strategies");

const ANY = "";

function options(values: Iterable<string>, all: string, label: (value: string) => string = humanize) {
  return [{ value: ANY, label: all }, ...[...new Set(values)].sort().map((value) => ({ value, label: label(value) }))];
}

/** The board with filters (plan §6.2). The filters live in the address, so a view can be linked. */
export default function Strategies() {
  const me = useMe();
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const allowed = me.sections.includes("performance");
  const { data, error, isPending, refetch } = useQuery({ ...strategiesQuery, enabled: allowed });

  if (!allowed) {
    return (
      <EmptyState title="Strategies are not part of your access">
        They show fund performance, which the owner has not shared with this account.
      </EmptyState>
    );
  }

  const set = (patch: Partial<typeof search>) => void navigate({ search: (previous) => ({ ...previous, ...patch }), replace: true });
  const needle = (search.q ?? "").trim().toLowerCase();
  const matches = (row: StrategyRow) =>
    (!search.status || row.status === search.status) &&
    (!search.market || row.markets.includes(search.market)) &&
    (!search.family || row.family === search.family) &&
    (!needle || row.key.toLowerCase().includes(needle) || row.name.toLowerCase().includes(needle));
  const rows = (data ?? []).filter(matches);
  const filtered = Boolean(search.status || search.market || search.family || needle);

  return (
    <div className="flex flex-col gap-gap p-pad">
      <PageHeader title="Strategies" lead="Each strategy trades its own share of the paper book. A row opens its page; its arrow shows its limits and schedule." />
      <div className="grid grid-cols-2 items-end gap-3 sm:flex sm:flex-wrap">
        <TextField label="Find a strategy" type="search" value={search.q ?? ""} onChange={(q) => set({ q: q || undefined })} className="col-span-2 sm:w-64" />
        <SelectField label="Status" value={search.status ?? ANY} onChange={(status) => set({ status: status || undefined })} className="sm:w-40" options={options((data ?? []).map((row) => row.status), "Any status", (status) => statusLook(status).label)} />
        <SelectField label="Market" value={search.market ?? ANY} onChange={(market) => set({ market: market || undefined })} className="sm:w-40" options={options((data ?? []).flatMap((row) => row.markets), "Any market", (market) => market)} />
        <SelectField label="Family" value={search.family ?? ANY} onChange={(family) => set({ family: family || undefined })} className="sm:w-40" options={options((data ?? []).map((row) => row.family), "Any family")} />
        {filtered && (
          <button type="button" onClick={() => set({ q: undefined, status: undefined, market: undefined, family: undefined })} className="h-control text-ui text-accent hover:underline hover:underline-offset-4">
            Clear filters
          </button>
        )}
      </div>
      <Panel title={filtered ? "Matching strategies" : "All strategies"} meta={data ? (filtered ? `${rows.length} of ${data.length}` : String(data.length)) : undefined} flush>
        {isPending && (
          <div className="p-pad">
            <SkeletonRows rows={8} label="Loading strategies" />
          </div>
        )}
        {error && (
          <div className="p-pad">
            <ErrorState compact explanation={explainError(error, "The strategy board")} onRetry={() => void refetch()} />
          </div>
        )}
        {data && (
          <StrategyTable
            rows={rows}
            empty={
              filtered
                ? { title: "No strategy matches these filters", body: "Clear a filter or shorten the text to see more." }
                : { title: "No strategies are registered", body: "Seed them with make seed, then they appear here with their allocation." }
            }
          />
        )}
      </Panel>
      {canControl(me) && <ManualLine />}
    </div>
  );
}
