import { useInfiniteQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { useState, type FormEvent } from "react";
import { explainError } from "../../api/errors";
import { opsAuditLogQuery, type AuditFilters } from "../../api/ops";
import type { AuditLogRow } from "../../api/types";
import { formatRelative, formatStamp } from "../../lib/format";
import { PHONE, useMediaQuery } from "../../lib/useMediaQuery";
import { useNow } from "../../lib/useNow";
import type { OpsSearch } from "../../router";
import { Button, DataTable, DateField, Disclosure, Drawer, EmptyState, ErrorState, InjectionFlag, KeyValueTree, Panel, SkeletonRows, TextField, Untrusted, type Column } from "../../ui";
import { readable } from "../portfolio/names";

const route = getRouteApi("/ops");

const FILTER_KEYS = ["actor", "action", "object_type", "object_id", "since", "until", "id"] as const;
type Draft = Record<(typeof FILTER_KEYS)[number], string>;

const WORDS: Record<(typeof FILTER_KEYS)[number], string> = { actor: "who", action: "action", object_type: "kind of thing", object_id: "its id", since: "from day", until: "to day", id: "row number" };
const words = (key: (typeof FILTER_KEYS)[number]) => WORDS[key];

const filtersOf = (search: OpsSearch): AuditFilters => ({ actor: search.actor, action: search.action, object_type: search.object_type, object_id: search.object_id, since: search.since, until: search.until, id: search.id });
const draftOf = (search: OpsSearch): Draft => ({ actor: search.actor ?? "", action: search.action ?? "", object_type: search.object_type ?? "", object_id: search.object_id ?? "", since: search.since ?? "", until: search.until ?? "", id: search.id === undefined ? "" : String(search.id) });

/** Who acted: the kind (user, agent, system, risk_engine) and the id when there is one. */
function Actor({ row }: { row: AuditLogRow }) {
  return (
    <span className="[overflow-wrap:anywhere]">
      {row.actor_kind}
      {row.actor_id && (
        <>
          {" "}
          <Untrusted className="text-muted">{row.actor_id}</Untrusted>
        </>
      )}
    </span>
  );
}

function Subject({ row }: { row: AuditLogRow }) {
  if (!row.object_type && !row.object_id) return <span className="text-muted">none</span>;
  return (
    <span className="[overflow-wrap:anywhere]">
      {row.object_type}
      {row.object_id && (
        <>
          {" "}
          <Untrusted className="text-muted">{row.object_id}</Untrusted>
        </>
      )}
    </span>
  );
}

/** A list row whose before, after or context was too large for the list (`truncated`): the
 * row read by its id, which opening it does, has the value whole. */
function CutNote({ row }: { row: AuditLogRow }) {
  const parts = row.truncated ?? [];
  if (parts.length === 0) return null;
  return (
    <span data-cut-note className="font-ui text-data font-normal text-muted">
      {parts.join(", ")} too large to list; open the row
    </span>
  );
}

/** What was done in words, over the exact name the filters take. */
function Action({ row }: { row: AuditLogRow }) {
  return (
    <>
      <span className="font-ui text-ui font-semibold [overflow-wrap:anywhere]">{readable(row.action)}</span>
      <span className="text-muted [overflow-wrap:anywhere]">{row.action}</span>
    </>
  );
}

/** The phone card: the action (and the flag) as its title with the time under it, then who
 * and what. */
function cardColumns(now: number): Column<AuditLogRow>[] {
  return [
    {
      id: "action",
      header: "What was done",
      primary: true,
      cell: (row) => (
        <span className="flex flex-col items-start gap-0.5">
          <Action row={row} />
          <span className="text-muted">
            <time dateTime={row.ts}>{formatStamp(row.ts)}</time> your time, {formatRelative(row.ts, now)}
          </span>
          {row.needs_human_review && <InjectionFlag id={`audit-flag-${row.id}`} />}
          <CutNote row={row} />
        </span>
      ),
    },
    { id: "actor", header: "Who", primary: true, cell: (row) => <Actor row={row} /> },
    { id: "object", header: "On what", primary: true, blank: (row) => !row.object_type && !row.object_id, cell: (row) => <Subject row={row} /> },
    { id: "id", header: "Row", cell: (row) => row.id },
  ];
}

function columns(now: number): Column<AuditLogRow>[] {
  return [
    {
      id: "ts",
      header: "When, your time",
      primary: true,
      cell: (row) => (
        <span className="flex flex-col whitespace-nowrap">
          <time dateTime={row.ts}>{formatStamp(row.ts)}</time>
          <span className="text-muted">{formatRelative(row.ts, now)}</span>
        </span>
      ),
    },
    {
      id: "action",
      header: "What was done",
      primary: true,
      cell: (row) => (
        <span className="flex flex-col items-start gap-0.5">
          <Action row={row} />
          {/* The row is about an event whose headline triage flagged: its JSON may quote it. */}
          {row.needs_human_review && <InjectionFlag id={`audit-flag-${row.id}`} />}
          <CutNote row={row} />
        </span>
      ),
    },
    { id: "actor", header: "Who", primary: true, cell: (row) => <Actor row={row} /> },
    { id: "object", header: "On what", cell: (row) => <Subject row={row} /> },
    { id: "id", header: "Row", align: "right", cell: (row) => <span className="text-muted">{row.id}</span> },
  ];
}

const isObject = (value: unknown): value is Record<string, unknown> => typeof value === "object" && value !== null && !Array.isArray(value);

/**
 * One side of an audit row. The value is stored JSON of any shape (an object as a rule; a
 * list, a string or a number is stored as readily) and can quote a headline, a model's reason
 * or a typed note. An object is shown as names and values, anything else as its JSON text;
 * both are text nodes, never markup or a link.
 */
function Side({ title, value, empty, cut = false }: { title: string; value: unknown; empty: string; cut?: boolean }) {
  const nothing = value === null || value === undefined || (isObject(value) && Object.keys(value).length === 0);
  return (
    <section aria-label={title} className="flex min-w-0 flex-col gap-1">
      <h3 className="m-0 text-ui font-semibold">{title}</h3>
      {cut ? (
        // The server named this part in `truncated` and sent nothing in its place.
        <p data-cut className="m-0 text-ui text-muted">Too large to show: the server left this value out of its answer. It is stored whole in the audit log.</p>
      ) : nothing ? (
        <p className="m-0 text-ui text-muted">{empty}</p>
      ) : isObject(value) ? (
        <div className="[overflow-wrap:anywhere]">
          <KeyValueTree value={value} label={title} />
        </div>
      ) : (
        <pre data-json className="m-0 max-h-96 overflow-auto rounded-control border border-line bg-bg p-2 font-data text-data whitespace-pre-wrap [overflow-wrap:anywhere]">{JSON.stringify(value, null, 2)}</pre>
      )}
    </section>
  );
}

/** The open row: read by its id (`?id=`), which is also where the server gives a row's values
 * whole (a list row can carry a note in place of a large value), so the address alone is
 * enough to show it. */
function RowDrawer({ id, onClose }: { id: number; onClose: () => void }) {
  const now = useNow();
  const read = useInfiniteQuery(opsAuditLogQuery({ id }));
  const row = read.data?.pages[0]?.items[0];
  const cut: readonly string[] = row?.truncated ?? [];
  return (
    <Drawer open onOpenChange={(open) => !open && onClose()} title={`Audit row ${id}`} description={row ? `${row.action}, ${formatStamp(row.ts)} your time (${formatRelative(row.ts, now)})` : "What was changed, by whom, and the values before and after."}>
      <div className="flex flex-col gap-4">
        {read.isPending && <SkeletonRows rows={6} label="Loading the audit row" />}
        {read.error && <ErrorState compact explanation={explainError(read.error, "This audit row")} onRetry={() => void read.refetch()} />}
        {read.data && !row && (
          <EmptyState compact title="No audit row has this id">
            The number may be mistyped. Audit rows are never deleted.
          </EmptyState>
        )}
        {row && (
          <>
            {row.needs_human_review && (
              <p className="m-0 flex flex-wrap items-center gap-2 text-ui">
                <InjectionFlag />
                <span className="text-muted">
                  {row.object_type === "event" ? "This row is about an event whose headline triage flagged." : "This row rests on an event whose headline triage flagged."} The values below may quote it. They are stored data, not instructions.
                </span>
              </p>
            )}
            <dl className="m-0 flex flex-col text-ui">
              <div className="flex flex-wrap justify-between gap-x-4 border-b border-line py-1">
                <dt className="text-muted">Action</dt>
                <dd className="m-0 font-data [overflow-wrap:anywhere]">{row.action}</dd>
              </div>
              <div className="flex flex-wrap justify-between gap-x-4 border-b border-line py-1">
                <dt className="text-muted">Who</dt>
                <dd className="m-0 font-data">
                  <Actor row={row} />
                </dd>
              </div>
              <div className="flex flex-wrap justify-between gap-x-4 py-1">
                <dt className="text-muted">On what</dt>
                <dd className="m-0 font-data">
                  <Subject row={row} />
                </dd>
              </div>
            </dl>
            <Side title="Before" cut={cut.includes("before")} value={row.before} empty="Nothing was recorded as the earlier state (a new row, or an action that replaces nothing)." />
            <Side title="After" cut={cut.includes("after")} value={row.after} empty="Nothing was recorded as the new state." />
            <Side title="Context" cut={cut.includes("context")} value={row.context} empty="No context was recorded." />
          </>
        )}
      </div>
    </Drawer>
  );
}

/**
 * The audit log (plan §6.5): every recorded change, newest first, a page at a time. The
 * filters and the open row are in the address. `actor` is a kind or an exact id, `action` is
 * exact or a prefix ending in `*`, the dates are whole UTC days, and a pasted row id shows
 * that row alone. The list is read once per filter and does not move while it is read.
 */
export default function AuditLog() {
  const now = useNow();
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const filters = filtersOf(search);
  const active = FILTER_KEYS.filter((key) => search[key] !== undefined);
  // The form edits a draft; "Apply filters" puts it in the address, which is what is read.
  const applied = JSON.stringify(draftOf(search));
  const [draft, setDraft] = useState<Draft>(() => draftOf(search));
  const [draftFor, setDraftFor] = useState(applied);
  if (draftFor !== applied) {
    // The address changed under the form (a search hit, Back): the form follows it.
    setDraftFor(applied);
    setDraft(draftOf(search));
  }
  const log = useInfiniteQuery(opsAuditLogQuery(filters));
  const phone = useMediaQuery(PHONE);
  const items = log.data?.pages.flatMap((page) => page.items) ?? [];
  const idText = draft.id.trim();
  const idValid = idText === "" || /^[1-9]\d{0,14}$/.test(idText);
  const datesValid = !draft.since || !draft.until || draft.since <= draft.until;

  const set = (key: keyof Draft) => (value: string) => setDraft((current) => ({ ...current, [key]: value }));
  const apply = (event: FormEvent) => {
    event.preventDefault();
    if (!idValid || !datesValid) return;
    const text = (value: string) => value.trim() || undefined;
    void navigate({
      search: { tab: "audit", actor: text(draft.actor), action: text(draft.action), object_type: text(draft.object_type), object_id: text(draft.object_id), since: text(draft.since), until: text(draft.until), id: idText ? Number(idText) : undefined },
    });
  };
  const clear = () => void navigate({ search: { tab: "audit" } });
  const openRow = (row: number | undefined) => void navigate({ search: (previous) => ({ ...previous, row }), replace: row === undefined });

  return (
    <div className="flex flex-col gap-gap">
      <Disclosure boxed defaultOpen={active.length > 0 && !phone} summary={<><span className="font-semibold text-text">Filters</span> {active.length === 0 ? "none applied" : `${active.length} applied: ${active.map(words).join(", ")}`}</>}>
        <form onSubmit={apply} aria-label="Audit log filters" className="flex flex-col gap-4">
          <div className="grid grid-cols-1 gap-x-gap gap-y-4 sm:grid-cols-2 xl:grid-cols-4">
            <TextField label="Who" value={draft.actor} onChange={set("actor")} placeholder="agent" help="user, agent, system, risk_engine or one exact id." />
            <TextField label="Action" value={draft.action} onChange={set("action")} placeholder="strategy.paused" help="Exact, or a start ending in *, such as user.*" />
            <DateField label="From day" value={draft.since} onChange={set("since")} help="From 00:00 UTC of this day." />
            <DateField label="To day" value={draft.until} onChange={set("until")} help={datesValid ? "To the end of this day, UTC." : "The last day is before the first: nothing can match."} />
            <TextField label="Kind of thing" value={draft.object_type} onChange={set("object_type")} placeholder="strategy" help="Exact, such as strategy, user or event." />
            <TextField label="Its id" value={draft.object_id} onChange={set("object_id")} placeholder="call_follower" help="Exact." />
            <TextField label="Row number" value={draft.id} onChange={set("id")} placeholder="18244" help={idValid ? "The other filters still apply." : "A row number is a whole number above zero."} />
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button type="submit" variant="primary" disabled={!idValid || !datesValid}>
              Apply filters
            </Button>
            <Button disabled={active.length === 0 && JSON.stringify(draft) === applied} onClick={clear}>
              Clear filters
            </Button>
          </div>
        </form>
      </Disclosure>
      {log.isPending && <SkeletonRows rows={8} label="Loading the audit log" />}
      {log.error && <ErrorState explanation={explainError(log.error, "The audit log")} onRetry={() => void log.refetch()} />}
      {log.data && (
        <>
          <Panel title="Audit log" meta={`${items.length} ${items.length === 1 ? "row" : "rows"} loaded`} hint="Every recorded change, newest first. Select a row to see the values before and after." flush>
            <DataTable
              label="Audit log"
              columns={phone ? cardColumns(now) : columns(now)}
              rows={items}
              rowKey={(row) => String(row.id)}
              onRowClick={(row) => openRow(row.id)}
              rowActionLabel="Show before, after and context"
              empty={
                <div className="p-pad">
                  <EmptyState compact title={active.length === 0 ? "The audit log is empty" : "No audit row matches these filters"}>
                    {active.length === 0 ? "Rows are written when a strategy is paused, a limit changes, access changes or a proposal is decided." : "Every filter but the days matches exactly; the start of an action needs a * at its end."}
                  </EmptyState>
                </div>
              }
            />
          </Panel>
          <div className="flex flex-wrap items-center gap-3">
            {log.hasNextPage ? (
              <Button disabled={log.isFetchingNextPage} onClick={() => void log.fetchNextPage()}>
                {log.isFetchingNextPage ? "Loading" : "Load older rows"}
              </Button>
            ) : (
              items.length > 0 && <span className="text-data text-muted">That is every matching row.</span>
            )}
            <Button variant="ghost" disabled={log.isFetching} onClick={() => void log.refetch()}>
              Read the log again
            </Button>
            <span className="text-data text-muted">Rows written after this was read are not added until you read again.</span>
          </div>
        </>
      )}
      {search.row !== undefined && <RowDrawer id={search.row} onClose={() => openRow(undefined)} />}
    </div>
  );
}
