import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { explainError } from "../../api/errors";
import { setRiskLimit } from "../../api/mutate";
import { riskLimitsQuery } from "../../api/queries";
import type { RiskLimitOut } from "../../api/types";
import { formatAmount, formatStamp } from "../../lib/format";
import { useControl } from "../../shell/controls";
import { Button, DataTable, Disclosure, EmptyState, ErrorState, GuardedDialog, Panel, SelectField, SkeletonRows, Stat, TextField, type Column } from "../../ui";
import { ChangeDiff } from "../shared/ChangeDiff";

type Scope = "global" | "portfolio";

const UNIT: Record<RiskLimitOut["unit"], (value: number) => string> = {
  pct: (value) => `${value}%`,
  usd: (value) => formatAmount(value, "USD", 0),
  hours: (value) => `${value} h`,
  flag: (value) => (value === 1 ? "on (1)" : "off (0)"),
};
const SOURCE: Record<RiskLimitOut["source"], string> = {
  portfolio: "this portfolio's own value",
  global: "the value for every portfolio",
  default: "the engine default",
};
const show = (limit: RiskLimitOut, value: number | null | undefined) => (value === null || value === undefined ? "not set" : UNIT[limit.unit](value));
const winner = (limit: RiskLimitOut) => (limit.source === "portfolio" ? limit.portfolio_row : limit.source === "global" ? limit.global_row : null);

const COLUMNS: Column<RiskLimitOut>[] = [
  {
    id: "limit",
    header: "Limit",
    primary: true,
    cell: (limit) => (
      <span className="flex flex-col">
        <span className="font-ui text-ui">{limit.label}</span>
        <span className="text-muted">{limit.key}</span>
      </span>
    ),
    sortValue: (limit) => limit.key,
  },
  { id: "value", header: "In force", primary: true, align: "right", cell: (limit) => <span className="font-semibold">{show(limit, limit.effective)}</span>, sortValue: (limit) => limit.effective },
  {
    id: "source",
    header: "Comes from",
    primary: true,
    cell: (limit) => (
      <span className="flex flex-col">
        {SOURCE[limit.source]}
        {limit.global_shadowed && <span className="text-muted">a portfolio row overrides the global value</span>}
      </span>
    ),
    sortValue: (limit) => limit.source,
  },
  { id: "band", header: "Allowed", help: "The values the owner may set it to.", align: "right", cell: (limit) => <span className="whitespace-nowrap">{limit.min} to {limit.max}</span> },
  {
    id: "overrides",
    header: "Strategies with their own",
    align: "right",
    cell: (limit) => (limit.overridden_by ?? []).length || <span className="text-muted">none</span>,
    sortValue: (limit) => (limit.overridden_by ?? []).length,
  },
];

function EditDialog({ limit: live, onClose }: { limit: RiskLimitOut; onClose: () => void }) {
  const control = useControl();
  // The limit as it was when the dialog opened. `expected` comes from this, never from the
  // refetched row, so a change made elsewhere in the meantime is refused by the server (409).
  const [limit] = useState(live);
  const value_ = (row: RiskLimitOut["global_row"]) => row?.value ?? null;
  const moved = value_(live.global_row) !== value_(limit.global_row) || value_(live.portfolio_row) !== value_(limit.portfolio_row) || live.effective !== limit.effective;
  const [scope, setScope] = useState<Scope>("global");
  const [text, setText] = useState("");
  const inScope = (scope === "portfolio" ? limit.portfolio_row : limit.global_row)?.value ?? null;
  const value = Number(text);
  const valid = text.trim() !== "" && Number.isFinite(value) && value >= limit.min && value <= limit.max && (limit.unit !== "flag" || value === 0 || value === 1);
  const ready = valid && value !== inScope;
  return (
    <GuardedDialog
      open
      onOpenChange={(open) => !open && onClose()}
      title={`Change ${limit.key}`}
      description={`${limit.label}. The risk layer refuses any order that would break this limit, for every strategy. The value in force now is ${show(limit, limit.effective)}, from ${SOURCE[limit.source]}.`}
      confirmLabel="Change limit"
      typeToConfirm={limit.key}
      ready={ready}
      stale={moved && `Now: every portfolio ${show(live, value_(live.global_row))}, this portfolio ${show(live, value_(live.portfolio_row))}, in force ${show(live, live.effective)}.`}
      onConfirm={(reason, attemptKey) =>
        control(setRiskLimit(limit.key, { value, portfolio_scope: scope, expected: inScope, confirm: limit.key, reason }), attemptKey, (result) => {
          const effective = result.after?.effective;
          const base = `Changed ${limit.key} to ${show(limit, value)}`;
          if (result.after?.shadowed) return `${base}, but a portfolio row overrides the global value: ${typeof effective === "number" ? show(limit, effective) : "the portfolio's own value"} stays in force here`;
          return typeof effective === "number" ? `${base}; ${show(limit, effective)} is in force` : base;
        })
      }
    >
      <div className="grid grid-cols-2 gap-gap">
        <SelectField
          label="Applies to"
          value={scope}
          onChange={(next) => setScope(next as Scope)}
          options={[
            { value: "global", label: "Every portfolio" },
            { value: "portfolio", label: "This portfolio only" },
          ]}
        />
        <TextField
          label={limit.unit === "flag" ? "New value, 0 or 1" : `New value, ${limit.field}`}
          type="number"
          min={limit.min}
          max={limit.max}
          value={text}
          onChange={setText}
          help={`Allowed: ${limit.min} to ${limit.max}. Engine default ${show(limit, limit.default)}.`}
        />
      </div>
      <p aria-label="What will change" className="m-0 rounded-control border border-line p-2 font-data text-data">
        {scope === "global" ? "Value for every portfolio" : "This portfolio's own value"}: {show(limit, inScope)} <span aria-hidden="true">→</span>
        <span className="sr-only"> changes to </span> {valid ? show(limit, value) : <span className="text-muted">enter a value from {limit.min} to {limit.max}</span>}
        <span className="block text-muted">The enforced band is {limit.min} to {limit.max}.</span>
        {scope === "global" && limit.portfolio_row && <span className="block text-muted">A portfolio row overrides the global value: {show(limit, limit.portfolio_row.value)} keeps winning here.</span>}
        {(limit.overridden_by ?? []).length > 0 && (
          <span className="block text-muted">
            Strategies with their own value keep it: {(limit.overridden_by ?? []).map((override) => `${override.strategy} ${show(limit, override.value)}`).join(", ")}.
          </span>
        )}
      </p>
    </GuardedDialog>
  );
}

function Detail({ limit, onEdit }: { limit: RiskLimitOut; onEdit: () => void }) {
  const row = winner(limit);
  const overrides = limit.overridden_by ?? [];
  return (
    <div className="flex flex-col gap-4">
      <dl className="m-0 flex flex-wrap gap-x-10 gap-y-3">
        <Stat label="Every portfolio">{show(limit, limit.global_row?.value)}</Stat>
        <Stat label="This portfolio">{show(limit, limit.portfolio_row?.value)}</Stat>
        <Stat label="Engine default">{show(limit, limit.default)}</Stat>
        <Stat label="Last set by" sub={row ? formatStamp(row.set_at) : undefined}>{row ? (row.set_by ?? row.set_by_kind) : "never changed"}</Stat>
        {overrides.length > 0 && (
          <Stat label="Strategies with their own value">
            {overrides.map((override) => (
              <span key={override.strategy} className="block">
                {override.strategy} {show(limit, override.value)}
              </span>
            ))}
          </Stat>
        )}
        <Stat label="Setting">{limit.field}</Stat>
      </dl>
      <div>
        <Button variant="danger" icon="warn" onClick={onEdit}>
          Change limit
        </Button>
      </div>
    </div>
  );
}

/**
 * Every limit the deterministic risk layer enforces: the value in force, where it comes from,
 * the engine default, and who set it. Owner only. A change is two steps away on purpose: open
 * the row, then the guarded dialog, which wants the key typed back.
 */
export function RiskLimits() {
  const { data, error, isPending, refetch } = useQuery(riskLimitsQuery);
  const [editing, setEditing] = useState<string | null>(null);
  if (isPending) return <SkeletonRows rows={8} label="Loading risk limits" />;
  if (error) return <ErrorState compact explanation={explainError(error, "Risk limits")} onRetry={() => void refetch()} />;
  const target = data.limits.find((limit) => limit.key === editing);
  return (
    <div className="flex flex-col gap-gap">
      <Panel title="Risk limits" meta={String(data.limits.length)} hint="An order that would break one of these is refused, whichever strategy asked. Open a row to change its limit." flush>
        <DataTable
          label="Risk limits"
          columns={COLUMNS}
          rows={data.limits}
          rowKey={(limit) => limit.key}
          expandLabel="scopes and the change control"
          expand={(limit) => <Detail limit={limit} onEdit={() => setEditing(limit.key)} />}
        />
      </Panel>
      <Disclosure boxed summary={data.history.length > 0 ? `Change history, ${data.history.length}` : "Change history"}>
        {data.history.length === 0 ? (
          <EmptyState compact title="No limit has been changed">
            Every limit is at the engine default. A change is listed here with the old and new value, who made it and why.
          </EmptyState>
        ) : (
          <ol className="m-0 flex list-none flex-col gap-3 p-0">
            {data.history.map((change) => (
              <li key={change.audit_id} className="flex flex-col gap-0.5 border-b border-line pb-3 last:border-b-0 last:pb-0">
                <p className="m-0 text-ui">
                  {change.key} <span className="text-muted">({change.scope || "scope not recorded"}) by {change.actor ?? "the system"}, {formatStamp(change.at)}</span>
                </p>
                <ChangeDiff before={change.before} after={change.after} />
                {change.reason && <p className="m-0 text-data break-words text-muted">Reason: {change.reason}</p>}
              </li>
            ))}
          </ol>
        )}
      </Disclosure>
      <Disclosure boxed summary="What cannot be changed from any screen">
        <ul className="m-0 flex list-none flex-col gap-1.5 p-0 text-ui">
          {data.not_editable.map((line) => (
            <li key={line} className="break-words">{line}</li>
          ))}
        </ul>
      </Disclosure>
      {target && <EditDialog key={target.key} limit={target} onClose={() => setEditing(null)} />}
    </div>
  );
}
