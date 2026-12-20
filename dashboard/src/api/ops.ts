import { infiniteQueryOptions, queryOptions } from "@tanstack/react-query";
import { ApiError, apiUrl, failureDetail, getJson, requestHeaders, v1 } from "./client";
import { keys, query } from "./queries";
import type { AccessOptions, ActivityPage, AuditLogPage, CostBy, CostRange, DisplayPrefs, OpsBudgetOut, OpsCostOut, OpsDataQualityOut, OpsDoctorOut, OpsJobRunsPage, OpsJobsOut } from "./types";

// Operations and settings reads (M7), admin only. The jobs table and the budget sit under
// "ops", so the activity feed's `jobs` topic refetches them as runs start and finish. The
// rest sit under "ops-held": a run history, the audit log and the activity list are things
// a person reads row by row, so they change only when asked (lessons/0029); the doctor and
// the data-quality reads are slow probes that are re-run by their own button.
const enc = encodeURIComponent;
const HELD = { staleTime: Infinity, refetchOnWindowFocus: false, refetchOnReconnect: false } as const;
const held = (...rest: readonly unknown[]) => ["ops-held", ...rest] as const;

export const opsJobsQuery = queryOptions({
  queryKey: ["ops", "jobs"],
  queryFn: ({ signal }) => getJson<OpsJobsOut>(v1("/ops/jobs"), signal),
  refetchInterval: 60_000,
});

/** One job's runs, newest first, a page at a time. */
export const opsJobRunsQuery = (key: string) =>
  infiniteQueryOptions({
    queryKey: held("runs", key),
    queryFn: ({ pageParam, signal }) => getJson<OpsJobRunsPage>(v1(`/ops/jobs/${enc(key)}/runs${query({ cursor: pageParam, limit: 25 })}`), signal),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor ?? null,
    ...HELD,
  });

export const opsDoctorQuery = queryOptions({
  queryKey: held("doctor"),
  queryFn: ({ signal }) => getJson<OpsDoctorOut>(v1("/ops/doctor"), signal),
  ...HELD,
});

export const opsCostQuery = (range: CostRange, by: CostBy) =>
  queryOptions({
    queryKey: ["ops", "cost", range, by],
    queryFn: ({ signal }) => getJson<OpsCostOut>(v1(`/ops/cost${query({ range, by })}`), signal),
    staleTime: 60_000,
  });

export const opsBudgetQuery = queryOptions({
  queryKey: ["ops", "budget"],
  queryFn: ({ signal }) => getJson<OpsBudgetOut>(v1("/ops/budget"), signal),
  staleTime: 60_000,
});

export const opsDataQualityQuery = queryOptions({
  queryKey: held("data-quality"),
  queryFn: ({ signal }) => getJson<OpsDataQualityOut>(v1("/ops/data-quality"), signal),
  ...HELD,
});

/** The audit log's filters, as the address holds them. Dates are YYYY-MM-DD, read as UTC days. */
export interface AuditFilters {
  actor?: string;
  action?: string;
  object_type?: string;
  object_id?: string;
  since?: string;
  until?: string;
  /** One pasted row id. */
  id?: number;
}

/** The start of the UTC day after `day` (YYYY-MM-DD), as the API's exclusive `until`. */
function dayAfter(day: string): string {
  const [year, month, date] = day.split("-").map(Number);
  return new Date(Date.UTC(year!, month! - 1, date! + 1)).toISOString();
}

/** `since` starts at 00:00 UTC of its day; `until` includes its whole day (the API's `until`
 * is exclusive, so the next midnight is sent). */
export function auditParams(filters: AuditFilters): Record<string, string | number | undefined> {
  return {
    actor: filters.actor,
    action: filters.action,
    object_type: filters.object_type,
    object_id: filters.object_id,
    since: filters.since ? `${filters.since}T00:00:00Z` : undefined,
    until: filters.until ? dayAfter(filters.until) : undefined,
    id: filters.id,
  };
}

export const opsAuditLogQuery = (filters: AuditFilters) =>
  infiniteQueryOptions({
    queryKey: held("audit", auditParams(filters)),
    queryFn: ({ pageParam, signal }) => getJson<AuditLogPage>(v1(`/ops/audit-log${query({ ...auditParams(filters), cursor: pageParam, limit: 50 })}`), signal),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor ?? null,
    ...HELD,
  });

/** The newest items of the last 24 hours of the activity feed, limited to `kinds` when given
 * (a comma list). The feed has no older pages: `GET /activity` pages forward only. */
export const opsActivityQuery = (kinds: string | undefined) =>
  queryOptions({
    queryKey: held("activity", kinds ?? ""),
    queryFn: ({ signal }) => getJson<ActivityPage>(v1(`/activity${query({ limit: 200, kinds })}`), signal),
    ...HELD,
  });

export const accessOptionsQuery = queryOptions({
  queryKey: [...keys.users, "options"],
  queryFn: ({ signal }) => getJson<AccessOptions>(v1("/access/options"), signal),
  staleTime: 5 * 60_000,
});

/** Saves the caller's own Display choices (all six). Refused (403) while previewing someone. */
export async function saveDisplay(prefs: DisplayPrefs): Promise<DisplayPrefs> {
  const path = v1("/me/display");
  let resp: Response;
  try {
    resp = await fetch(apiUrl(path), { method: "PUT", headers: requestHeaders({ "Content-Type": "application/json" }), body: JSON.stringify(prefs) });
  } catch {
    throw new ApiError(path, null, "no response from the API");
  }
  if (!resp.ok) throw new ApiError(path, resp.status, await failureDetail(resp));
  return (await resp.json()) as DisplayPrefs;
}
