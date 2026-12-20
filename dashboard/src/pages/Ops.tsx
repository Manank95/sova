import { getRouteApi } from "@tanstack/react-router";
import { lazy, Suspense, type ReactNode } from "react";
import { OPS_TABS, type OpsTab } from "../router";
import { canControl } from "../shell/controls";
import { useMe } from "../shell/MeContext";
import { EmptyState, SkeletonRows, TabPanel, Tabs } from "../ui";

const route = getRouteApi("/ops");
// Each tab is its own chunk, fetched when it is first opened.
const Jobs = lazy(() => import("./ops/Jobs"));
const Doctor = lazy(() => import("./ops/Doctor"));
const Cost = lazy(() => import("./ops/Cost"));
const DataQuality = lazy(() => import("./ops/DataQuality"));
const AuditLog = lazy(() => import("./ops/AuditLog"));
const Activity = lazy(() => import("./ops/Activity"));

const TABS: readonly { value: OpsTab; label: string; loading: string }[] = [
  { value: "jobs", label: "Jobs", loading: "Loading the jobs" },
  { value: "doctor", label: "Doctor", loading: "Loading the doctor's checks" },
  { value: "cost", label: "Cost", loading: "Loading the model spend" },
  { value: "quality", label: "Data quality", loading: "Loading the data-quality reads" },
  { value: "audit", label: "Audit log", loading: "Loading the audit log" },
  { value: "activity", label: "Activity", loading: "Loading the activity" },
];

function Later({ label, children }: { label: string; children: ReactNode }) {
  return <Suspense fallback={<SkeletonRows rows={5} label={label} />}>{children}</Suspense>;
}

/**
 * Operations (plan §6.5, M7): what the worker runs and when, the doctor's checks, model spend
 * against the budget, the data-quality reads, the audit log and the activity feed. Read-only:
 * nothing on this page starts, stops or changes anything. The owner's, acting as themselves:
 * for anyone else, and during a preview, no request is made and the page says why.
 */
export default function Ops() {
  const me = useMe();
  const { tab = "jobs" } = route.useSearch();
  const navigate = route.useNavigate();
  if (!canControl(me)) {
    return (
      <EmptyState icon="lock" title={me.viewing_as ? "Operations is not shown while previewing another person" : "Operations is the owner's"}>
        {me.viewing_as ? "It shows the worker, model spend and the audit log, which no access grant includes. Exit the preview to open it." : "It shows the worker, model spend and the audit log, which no access grant includes."}
      </EmptyState>
    );
  }
  const current = OPS_TABS.includes(tab) ? tab : "jobs";
  const panel = { jobs: <Jobs />, doctor: <Doctor />, cost: <Cost />, quality: <DataQuality />, audit: <AuditLog />, activity: <Activity /> } satisfies Record<OpsTab, ReactNode>;
  return (
    <div className="flex flex-col gap-gap p-pad">
      <div>
        <h1 className="m-0 text-title font-semibold">Operations</h1>
        <p className="m-0 max-w-measure text-ui text-muted">What runs, what it costs and what was changed. Read-only: nothing here starts, stops or changes anything.</p>
      </div>
      {/* Each tab keeps its own address: the other tabs' filters are dropped on a switch. */}
      <Tabs label="Operations" value={current} onValueChange={(value) => void navigate({ search: { tab: value === "jobs" ? undefined : (value as OpsTab) } })} tabs={TABS}>
        {TABS.map((entry) => (
          <TabPanel key={entry.value} value={entry.value}>
            {/* Only the open tab is mounted, so only its requests are made. */}
            {entry.value === current && <Later label={entry.loading}>{panel[entry.value]}</Later>}
          </TabPanel>
        ))}
      </Tabs>
    </div>
  );
}
