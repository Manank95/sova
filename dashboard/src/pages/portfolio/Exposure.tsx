import { useQuery } from "@tanstack/react-query";
import { explainError } from "../../api/errors";
import { portfolioExposureQuery } from "../../api/queries";
import type { ExposureBar, ExposureBy } from "../../api/types";
import { formatPct, humanize } from "../../lib/format";
import { chainRefOf, useChainParam } from "../../shell/audit/chainRef";
import { useMe } from "../../shell/MeContext";
import { CapBar, EmptyState, ErrorState, Icon, MoneyText, Panel, Segmented, SkeletonRows, StatusDot } from "../../ui";

const BY: readonly { value: ExposureBy; label: string; section?: string }[] = [
  { value: "strategy", label: "Strategy" },
  { value: "market", label: "Market" },
  { value: "currency", label: "Currency" },
  { value: "theme", label: "Theme" },
  { value: "instrument", label: "Instrument", section: "positions" },
];

/** A cap is a share of initial capital or of current equity; the bar is measured the same way. */
function measured(bar: ExposureBar): number {
  return (bar.cap_basis === "capital" ? bar.pct_of_capital : bar.pct) ?? 0;
}

function capWords(bar: ExposureBar): string {
  if (bar.cap_pct === null) return "no cap";
  const basis = bar.cap_basis === "capital" ? "of initial capital" : bar.cap_basis === "equity" ? "of equity" : "";
  return `cap ${formatPct(bar.cap_pct, 1)} ${basis}${bar.cap_key ? `, from ${humanize(bar.cap_key)}` : ""}`.trim();
}

function Row({ bar, scaleMax }: { bar: ExposureBar; scaleMax: number }) {
  const chain = useChainParam();
  const value = measured(bar);
  const target = chainRefOf(bar.ref);
  const words = `${bar.label}: ${formatPct(value, 1)}, ${capWords(bar)}${bar.over ? ", over the cap" : ""}`;
  return (
    <li className="grid grid-cols-[minmax(0,10rem)_minmax(0,1fr)_auto] items-center gap-x-3 gap-y-0.5 py-1.5 sm:grid-cols-[minmax(0,14rem)_minmax(0,1fr)_minmax(9rem,auto)]">
      <span className="min-w-0 truncate text-ui" title={bar.label}>
        {target ? (
          <button type="button" onClick={() => chain.open(target.kind, target.id)} className="max-w-full truncate text-left underline decoration-line underline-offset-2 hover:decoration-text">
            {bar.label}
          </button>
        ) : (
          bar.label
        )}
      </span>
      <span title={bar.detail ? `${capWords(bar)}. ${bar.detail}` : capWords(bar)}>
        <CapBar value={value} cap={bar.cap_pct} scaleMax={scaleMax} over={bar.over} label={words} />
      </span>
      <span className="flex items-center justify-end gap-2 font-data text-data whitespace-nowrap">
        {bar.over && <StatusDot tone="fault" shape="alert" label="over the cap" />}
        {formatPct(value, 1)} <MoneyText value={bar.exposure} className="text-muted" />
      </span>
      <span className="col-span-3 text-data text-muted sm:col-span-2 sm:col-start-2">
        {capWords(bar)}
        {bar.over && ", over the cap"}
      </span>
    </li>
  );
}

interface ExposureProps {
  by: ExposureBy;
  onBy: (by: ExposureBy) => void;
}

/** Gross exposure cut five ways, each bar against its risk cap where one applies. The tick is
 * the cap; the line under the bar says what the cap is a share of and which limit sets it. */
export function Exposure({ by, onBy }: ExposureProps) {
  const me = useMe();
  const options = BY.filter((option) => !option.section || me.sections.includes(option.section));
  const active = options.some((option) => option.value === by) ? by : "strategy";
  const { data, error, isPending, refetch } = useQuery(portfolioExposureQuery(active));
  const bars = data?.bars ?? [];
  const scaleMax = Math.max(1, ...bars.map(measured), ...bars.map((bar) => bar.cap_pct ?? 0)) * 1.08;
  return (
    <Panel title="Exposure" actions={<Segmented label="Exposure by" value={active} onChange={onBy} options={options} />}>
      {isPending && <SkeletonRows rows={4} label="Loading exposure" />}
      {error && <ErrorState compact explanation={explainError(error, "Exposure")} onRetry={() => void refetch()} />}
      {data && bars.length === 0 && (
        <EmptyState compact title={`No exposure by ${active}`}>
          Bars appear here once the book holds a position{active === "theme" ? " that is tied to a theme" : ""}.
        </EmptyState>
      )}
      {bars.length > 0 && (
        <ul aria-label={`Exposure by ${active}`} className="m-0 list-none divide-y divide-line p-0">
          {bars.map((bar) => (
            <Row key={bar.key} bar={bar} scaleMax={scaleMax} />
          ))}
        </ul>
      )}
      {(data?.notes ?? []).map((note) => (
        <p key={note} className="m-0 mt-2 flex items-start gap-1.5 text-data text-muted">
          <Icon name="info" size={14} className="mt-px shrink-0 text-info" />
          {note}
        </p>
      ))}
    </Panel>
  );
}
