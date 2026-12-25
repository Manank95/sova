import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { explainError } from "../api/errors";
import { themesQuery } from "../api/intel";
import type { ThemeStatus } from "../api/types";
import { canControl } from "../shell/controls";
import { useMe } from "../shell/MeContext";
import { EmptyState, ErrorState, Panel, Segmented, SkeletonRows } from "../ui";
import { DelayNote, IntelFrame, Notes } from "./intel/IntelFrame";
import { DebouncedField } from "./shared/DebouncedField";
import { FilterBar } from "./shared/FilterBar";
import { Duplicates } from "./themes/Duplicates";
import { ThemeTable } from "./themes/ThemeTable";

const route = getRouteApi("/themes");

const STATUS_OPTIONS: readonly { value: ThemeStatus; label: string }[] = [
  { value: "active", label: "Active" },
  { value: "dormant", label: "Dormant" },
  { value: "all", label: "All" },
];

function Page() {
  const me = useMe();
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const status = search.status ?? "active";
  const { data, error, isPending, refetch } = useQuery(themesQuery(status, search.q));
  return (
    <>
      <Panel title={status === "dormant" ? "Dormant themes" : status === "all" ? "All themes" : "Active themes"} meta={data ? String(data.items.length) : undefined} flush>
        <FilterBar active={Boolean(search.q || search.status)} onClear={() => void navigate({ search: (previous) => ({ ...previous, q: undefined, status: undefined }), replace: true })}>
          <DebouncedField label="Search titles, summaries and watch items" hideLabel type="search" placeholder="Search themes" value={search.q ?? ""} onCommit={(q) => void navigate({ search: (previous) => ({ ...previous, q: q || undefined }), replace: true })} className="w-full sm:w-80" />
          <Segmented label="Status" value={status} onChange={(next) => void navigate({ search: (previous) => ({ ...previous, status: next === "active" ? undefined : next }), replace: true })} options={STATUS_OPTIONS} />
        </FilterBar>
        {isPending && (
          <div className="p-pad">
            <SkeletonRows rows={8} label="Loading themes" />
          </div>
        )}
        {error && (
          <div className="p-pad">
            <ErrorState compact explanation={explainError(error, "Themes")} onRetry={() => void refetch()} />
          </div>
        )}
        {data && (
          <ThemeTable
            rows={data.items}
            sections={me.sections}
            delayed={Boolean(data.delayed_until)}
            empty={
              search.q ? (
                <EmptyState compact title={`No ${status === "all" ? "" : `${status} `}theme matches "${search.q}"`}>
                  Try fewer words, or switch the status to All.
                </EmptyState>
              ) : (
                <EmptyState compact title={status === "dormant" ? "No theme is dormant" : "No theme is being tracked"}>
                  News is grouped into themes several times a day; new ones appear here without a reload.
                </EmptyState>
              )
            }
          />
        )}
      </Panel>
      {data && (
        <div className="flex flex-col gap-1">
          <DelayNote until={data.delayed_until} />
          <Notes notes={data.notes} />
        </div>
      )}
      {canControl(me) && <Duplicates />}
    </>
  );
}

/** Themes (plan §6.4): what the engine thinks is going on across events. */
export default function Themes() {
  return (
    <IntelFrame page="themes" lead="Stories behind the news: how far along, how often right, and how much money rides on them.">
      <Page />
    </IntelFrame>
  );
}
