import { useQuery } from "@tanstack/react-query";
import { explainError } from "../api/errors";
import { accessOptionsQuery } from "../api/ops";
import { usersQuery } from "../api/queries";
import type { AccessOptions, UserWithAccess } from "../api/types";
import { formatStamp, humanize } from "../lib/format";
import { canControl } from "../shell/controls";
import { useMe } from "../shell/MeContext";
import { useViewAs } from "../shell/UserMenu";
import { Badge, Button, DataTable, EmptyState, ErrorState, Icon, KeyValueTree, Panel, SkeletonRows, Untrusted, type Column } from "../ui";
import { SettingsFrame } from "./settings/SettingsFrame";

/** The commands that do today what this screen will do once logins exist (P6). */
const COMMANDS = [
  { command: "sova users list", does: "prints the people below and what each sees" },
  { command: "sova users add --email E --name N --reason R", does: "adds a person on the family plan with no sections yet" },
  { command: "sova users access <email> --sections a,b --hide-amounts on --reason R", does: "sets what that person sees; every change is written to the audit log" },
];

const list = (items: readonly string[], none: string) => (items.length === 0 ? <span className="text-muted">{none}</span> : items.join(", "));

function columns(options: AccessOptions | undefined, meId: string, viewAs: (id: string) => void): Column<UserWithAccess>[] {
  const label = (key: string) => options?.grantable.find((section) => section.key === key)?.label ?? humanize(key);
  return [
    {
      id: "person",
      header: "Person",
      primary: true,
      sortValue: (row) => row.display_name,
      cell: (row) => (
        <span className="flex min-w-0 flex-col">
          <span className="font-ui text-ui font-semibold [overflow-wrap:anywhere]">
            <Untrusted>{row.display_name}</Untrusted>
            {row.id === meId && <span className="font-normal text-muted"> (you)</span>}
          </span>
          <span className="text-muted [overflow-wrap:anywhere]">
            <Untrusted>{row.email}</Untrusted>, {row.role}
            {row.is_active === false && ", switched off"}
          </span>
        </span>
      ),
    },
    { id: "plan", header: "Plan", primary: true, sortValue: (row) => row.access.plan_key, cell: (row) => row.access.plan_key },
    {
      id: "sections",
      header: "Sections",
      primary: true,
      cell: (row) => <span className="[overflow-wrap:anywhere]">{row.role === "owner" ? "everything" : list(row.access.sections.map(label), "none granted")}</span>,
    },
    {
      id: "reports",
      header: "Report kinds",
      cell: (row) => <span className="[overflow-wrap:anywhere]">{row.role === "owner" || row.access.report_kinds.includes("*") ? "all" : list(row.access.report_kinds, "none")}</span>,
    },
    { id: "amounts", header: "Amounts", sortValue: (row) => (row.access.hide_amounts ? 1 : 0), cell: (row) => (row.access.hide_amounts ? "hidden" : "shown") },
    {
      id: "changed",
      header: "Access last changed",
      sortValue: (row) => row.access.updated_at ?? undefined,
      cell: (row) => (row.access.updated_at ? <time dateTime={row.access.updated_at}>{formatStamp(row.access.updated_at)}</time> : <span className="text-muted">never</span>),
    },
    {
      id: "preview",
      header: "Preview",
      cell: (row) =>
        row.id === meId ? (
          <span className="text-muted">this is you</span>
        ) : row.is_active === false ? (
          <span className="text-muted">switched off</span>
        ) : (
          <Button icon="eye" onClick={() => viewAs(row.id)}>
            View as
          </Button>
        ),
    },
  ];
}

function People() {
  const me = useMe();
  const viewAs = useViewAs();
  const users = useQuery(usersQuery);
  const options = useQuery(accessOptionsQuery);
  const rows = users.data ?? [];
  return (
    <>
      <Panel title="People" meta={users.data ? (rows.length === 1 ? "1 person" : `${rows.length} people`) : undefined} flush>
        {users.isPending && (
          <div className="p-pad">
            <SkeletonRows rows={3} label="Loading the people" />
          </div>
        )}
        {users.error && <ErrorState compact explanation={explainError(users.error, "The list of people")} onRetry={() => void users.refetch()} />}
        {users.data && (
          <DataTable
            label="People and what each sees"
            columns={columns(options.data, me.user.id, viewAs)}
            rows={rows}
            rowKey={(row) => row.id}
            expand={(row) =>
              Object.keys(row.access.overrides ?? {}).length === 0 ? (
                <p className="m-0 text-ui text-muted">No overrides: this person has exactly what the {row.access.plan_key} plan gives.</p>
              ) : (
                <div className="max-w-xl">
                  <p className="m-0 mb-1 text-data text-muted">Overrides on top of the {row.access.plan_key} plan</p>
                  <KeyValueTree value={row.access.overrides ?? {}} label="Plan overrides" />
                </div>
              )
            }
            expandLabel="plan overrides"
          />
        )}
        {users.data && rows.length === 1 && (
          <p className="m-0 border-t border-line p-pad text-ui text-muted">
            You are the only person. "View as" appears here, in the account menu and in search once someone else is added.
          </p>
        )}
      </Panel>
      <p className="m-0 flex max-w-3xl items-start gap-1.5 text-data text-muted">
        <Icon name="info" size={14} className="mt-px shrink-0 text-info" />
        "Hidden" amounts hide money figures only. Percentages stay, so anyone who knows one real figure (the starting capital, one position's size) can work the others out.
      </p>
      <div className="grid items-start gap-gap xl:grid-cols-2">
        <Panel title="What can be granted" meta={options.data ? `${options.data.grantable.length} sections` : undefined}>
          {options.isPending && <SkeletonRows rows={4} label="Loading the sections" />}
          {options.error && <ErrorState compact explanation={explainError(options.error, "The sections")} onRetry={() => void options.refetch()} />}
          {options.data && (
            <dl className="m-0 flex flex-col text-ui">
              {options.data.grantable.map((section) => (
                <div key={section.key} className="flex flex-col border-b border-line py-1 last:border-b-0">
                  <dt className="font-semibold">
                    {section.label} <span className="font-data text-data font-normal text-muted">{section.key}</span>
                  </dt>
                  <dd className="m-0 text-data text-muted">{section.contains}</dd>
                </div>
              ))}
              <div className="flex flex-col py-1">
                <dt className="font-semibold">Report kinds</dt>
                <dd className="m-0 font-data text-data text-muted [overflow-wrap:anywhere]">{list(options.data.report_kinds, "no report has been written yet")}</dd>
              </div>
            </dl>
          )}
        </Panel>
        <Panel title="Owner only" meta="cannot be granted to anyone">
          {options.isPending && <SkeletonRows rows={3} label="Loading the owner-only areas" />}
          {options.data && (
            <ul className="m-0 flex list-none flex-col p-0 text-ui">
              {options.data.admin_only.map((area) => (
                <li key={area.key} className="flex items-start gap-1.5 border-b border-line py-1 text-muted last:border-b-0">
                  <Icon name="lock" size={14} className="mt-0.5 shrink-0" />
                  <span className="min-w-0">
                    <span className="font-semibold">{area.label}</span>
                    <span className="block text-data">{area.reason}</span>
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Panel>
      </div>
    </>
  );
}

/**
 * Settings, Access. The screen that edits who sees what is built with logins in P6 (owner,
 * 2026-12-20): until then people are managed with `sova users` in a terminal, and this page
 * says so. For the owner it also lists, read-only, what `GET /users` and `GET /access/options`
 * hold; nothing here changes anything, and "View as" only switches what this browser shows.
 */
export default function SettingsAccess() {
  const me = useMe();
  const owner = canControl(me);
  return (
    <SettingsFrame page="access" lead="Who sees which sections, report kinds and amounts. Read-only here: changes are made in a terminal until logins arrive.">
      <section aria-label="How access is changed" className="flex max-w-3xl flex-col gap-2 rounded-panel border border-line bg-surface p-pad">
        <p className="m-0 flex items-center gap-2 text-ui font-semibold">
          <Badge>P6</Badge> The Access screen is built together with logins
        </p>
        <p className="m-0 text-ui text-muted">
          Nobody but the owner can sign in yet, so there is nothing to switch on from a screen. Until then the owner manages people in a terminal on the machine that runs Sova; each command asks for a reason and writes an audit row.
        </p>
        <dl className="m-0 flex flex-col gap-1.5">
          {COMMANDS.map((entry) => (
            <div key={entry.command} className="flex flex-col">
              <dt className="[overflow-wrap:anywhere]">
                <code>{entry.command}</code>
              </dt>
              <dd className="m-0 text-data text-muted">{entry.does}</dd>
            </div>
          ))}
        </dl>
      </section>
      {owner ? (
        <People />
      ) : (
        <EmptyState icon="lock" title={me.viewing_as ? "The list of people is not shown while previewing another person" : "The list of people is the owner's"}>
          {me.viewing_as ? "Exit the preview to see who has an account and what each person sees. What the previewed person has is in the bar at the top." : "It names everyone with an account and what each may see, which no access grant includes."}
        </EmptyState>
      )}
    </SettingsFrame>
  );
}
