import { useQuery } from "@tanstack/react-query";
import { explainError } from "../../api/errors";
import { portfolioExposureQuery } from "../../api/queries";
import type { ExposureBar, ExposureBy } from "../../api/types";
import { formatPct, humanize } from "../../lib/format";
import { chainRefOf, useChainParam } from "../../shell/audit/chainRef";
import { useMe } from "../../shell/MeContext";
import { BarList, Disclosure, EmptyState, ErrorState, Icon, MoneyText, Panel, Segmented, SkeletonRows, type BarItem } from "../../ui";
import { readable, useStrategyName } from "./names";

const BY: readonly { value: ExposureBy; label: string; section?: string }[] = [
  { value: "strategy", label: "Strategy" },
  { value: "market", label: "Market" },
  { value: "currency", label: "Currency" },
  { value: "theme", label: "Theme" },
  { value: "instrument", label: "Position", section: "positions" },
];
/** Bars in the first view; the rest are one click away. */
const FIRST = 7;

/** A cap is a share of initial capital or of current equity; the bar is measured the same way. */
function measured(bar: ExposureBar): number {
  return (bar.cap_basis === "capital" ? bar.pct_of_capital : bar.pct) ?? 0;
}

function capWords(bar: ExposureBar): string {
  if (bar.cap_pct === null) return "no limit";
  const basis = bar.cap_basis === "capital" ? "of the starting capital" : bar.cap_basis === "equity" ? "of the book" : "";
  return `limit ${formatPct(bar.cap_pct, 1)} ${basis}${bar.cap_key ? `, from ${humanize(bar.cap_key)}` : ""}`.trim();
}

/** What the length of a bar is a share of, said once for the list. */
function basisWords(bars: readonly ExposureBar[]): string {
  const capital = bars.some((bar) => bar.cap_basis === "capital");
  const tick = bars.some((bar) => bar.cap_pct !== null) ? " The tick is the limit the risk rules set." : "";
  return `${capital ? "Where a limit is set on the starting capital, the share is of that; otherwise of the book." : "Share of the book."}${tick}`;
}

interface ExposureProps {
  by: ExposureBy;
  onBy: (by: ExposureBy) => void;
}

/** What is invested, cut five ways, each bar against its risk limit where one applies. */
export function Exposure({ by, onBy }: ExposureProps) {
  const me = useMe();
  const chain = useChainParam();
  const nameOf = useStrategyName();
  const options = BY.filter((option) => !option.section || me.sections.includes(option.section));
  const active = options.some((option) => option.value === by) ? by : "strategy";
  const { data, error, isPending, refetch } = useQuery(portfolioExposureQuery(active));
  const bars = data?.bars ?? [];
  const used = bars.filter((bar) => measured(bar) > 0 || bar.over);
  const idle = bars.filter((bar) => !used.includes(bar));
  const max = Math.max(1, ...used.map(measured), ...used.map((bar) => bar.cap_pct ?? 0)) * 1.02;

  const nameFor = (bar: ExposureBar) => {
    if (active === "strategy") return nameOf(bar.key);
    // A concentration bucket's label is its key: "tag:energy".
    return /^[a-z_]+:[^\s]+$/.test(bar.label) ? readable(bar.label.slice(bar.label.indexOf(":") + 1)) : bar.label;
  };
  const item = (bar: ExposureBar): BarItem => {
    const target = chainRefOf(bar.ref);
    const name = nameFor(bar);
    const title = [bar.label, capWords(bar), bar.detail].filter(Boolean).join(". ");
    return {
      key: bar.key,
      label: target ? (
        <button type="button" title={title} onClick={() => chain.open(target.kind, target.id)} className="max-w-full truncate text-left underline decoration-line underline-offset-4 hover:decoration-text">
          {name}
        </button>
      ) : (
        <span title={title}>{name}</span>
      ),
      value: measured(bar),
      limit: bar.cap_pct,
      over: bar.over,
      figure: (
        <>
          <MoneyText value={bar.exposure} className="text-muted" /> <span className="ml-2">{formatPct(measured(bar), 1)}</span>
          {bar.cap_pct !== null && <span className="text-muted"> of {formatPct(bar.cap_pct, 1)}</span>}
        </>
      ),
      note: bar.over ? `Over the limit: ${capWords(bar)}` : undefined,
    };
  };

  return (
    <Panel title="Exposure and limits" hint={bars.length > 0 ? basisWords(bars) : undefined} actions={<Segmented label="Exposure by" value={active} onChange={onBy} options={options} />}>
      {isPending && <SkeletonRows rows={5} label="Loading exposure" />}
      {error && <ErrorState compact explanation={explainError(error, "Exposure")} onRetry={() => void refetch()} />}
      {data && used.length === 0 && (
        <EmptyState compact title={`Nothing is invested by ${active}`}>
          Bars appear here once the book holds a position{active === "theme" ? " that is tied to a theme" : ""}.
        </EmptyState>
      )}
      {used.length > 0 && <BarList label={`Exposure by ${active}`} items={used.slice(0, FIRST).map(item)} max={max} />}
      {used.length > FIRST && (
        <Disclosure summary={`${used.length - FIRST} smaller`} className="mt-3">
          <BarList label={`More exposure by ${active}`} items={used.slice(FIRST).map(item)} max={max} />
        </Disclosure>
      )}
      {idle.length > 0 && (
        <Disclosure summary={`${idle.length} with nothing invested`} className="mt-3">
          <ul className="m-0 flex list-none flex-col gap-1.5 p-0 text-data">
            {idle.map((bar) => (
              <li key={bar.key} className="flex justify-between gap-3">
                <span className="min-w-0 truncate">{nameFor(bar)}</span>
                <span className="shrink-0 text-muted">{capWords(bar)}</span>
              </li>
            ))}
          </ul>
        </Disclosure>
      )}
      {(data?.notes ?? []).map((note) => (
        <p key={note} className="m-0 mt-3 flex items-start gap-1.5 text-data text-muted">
          <Icon name="info" size={14} className="mt-0.5 shrink-0 text-info" />
          {note}
        </p>
      ))}
    </Panel>
  );
}
