import { useQuery } from "@tanstack/react-query";
import { getRouteApi, Link } from "@tanstack/react-router";
import { useState } from "react";
import { explainError } from "../api/errors";
import { reportsQuery } from "../api/intel";
import type { ReportEntry, ReportKind } from "../api/types";
import { useMe } from "../shell/MeContext";
import { Button, cx, EmptyState, ErrorState, PageHeader, Panel, Segmented, SkeletonRows } from "../ui";
import { ReportList } from "./reports/ReportList";
import { kindLabel, reportDay } from "./reports/reportRef";

const route = getRouteApi("/reports");
/** Reports shown per kind before "Show all": the newest are the ones that get read. */
const PER_KIND = 6;

function KindPanel({ kind, items, expanded }: { kind: ReportKind; items: ReportEntry[]; expanded: boolean }) {
  const [all, setAll] = useState(expanded);
  const shown = all ? items : items.slice(0, PER_KIND);
  return (
    <Panel
      title={kindLabel(kind.kind)}
      meta={`${items.length} ${items.length === 1 ? "report" : "reports"}, latest ${reportDay(kind.latest_date)}`}
      actions={
        kind.strategy && (
          <Link to="/strategies/$key" params={{ key: kind.strategy }} search={{ tab: "reports" }} className="text-data text-accent underline underline-offset-2">
            Written by {kind.strategy}
          </Link>
        )
      }
      flush
    >
      <ReportList items={shown} label={`${kindLabel(kind.kind)} reports`} />
      {items.length > PER_KIND && (
        <div className="border-t border-line px-pad py-1.5">
          <Button variant="ghost" aria-expanded={all} onClick={() => setAll((open) => !open)} className="-ml-2">
            {all ? `Show the newest ${PER_KIND}` : `Show all ${items.length}`}
          </Button>
        </div>
      )}
    </Panel>
  );
}

/** Reports (plan §6.5): the long-form output, by kind and date. */
export default function Reports() {
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const allowed = useMe().sections.includes("reports");
  const { data, error, isPending, refetch } = useQuery({ ...reportsQuery(), enabled: allowed });
  const kinds = data?.kinds ?? [];
  const kind = kinds.some((entry) => entry.kind === search.kind) ? search.kind! : "all";
  if (!allowed) {
    return (
      <EmptyState icon="lock" title="Reports are not part of your access">
        The owner can grant the reports section, and the report kinds you may read, with the sova users access command (in a terminal).
      </EmptyState>
    );
  }
  return (
    <div className="flex flex-col gap-gap p-pad">
      <PageHeader title="Reports" lead="What the strategies write up at the end of a run, kept as written. Pick one to read it." />
      {isPending && <SkeletonRows rows={8} label="Loading reports" />}
      {error && <ErrorState compact explanation={explainError(error, "Reports")} onRetry={() => void refetch()} />}
      {data && kinds.length === 0 && (
        <EmptyState icon="reports" title="There is no report to read yet">
          A report appears here after the strategy that writes it has run, and only for the report kinds the owner has shared with this account.
        </EmptyState>
      )}
      {kinds.length > 1 && (
        <div className="overflow-x-auto">
          <Segmented label="Kind" value={kind} onChange={(next) => void navigate({ search: { kind: next === "all" ? undefined : next }, replace: true })} options={[{ value: "all", label: "All kinds" }, ...kinds.map((entry) => ({ value: entry.kind, label: kindLabel(entry.kind) }))]} />
        </div>
      )}
      {data && kinds.length > 0 && (
        <div className={cx("grid items-start gap-gap", kind === "all" && kinds.length > 1 && "@min-[60rem]:grid-cols-2")}>
          {kinds
            .filter((entry) => kind === "all" || entry.kind === kind)
            .map((entry) => (
              <KindPanel key={`${entry.kind}:${kind}`} kind={entry} items={data.items.filter((item) => item.kind === entry.kind)} expanded={kind !== "all"} />
            ))}
        </div>
      )}
    </div>
  );
}
