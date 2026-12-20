import { Link } from "@tanstack/react-router";
import type { MouseEvent } from "react";
import type { ThemeRef } from "../../api/types";
import { cx, Untrusted } from "../../ui";

export { InjectionFlag } from "../../ui";

// 32 px tall on a phone, where a chip is a tap target; the row height elsewhere.
const CHIP = "inline-flex min-h-8 items-center rounded-cell border border-line px-1.5 font-data text-data whitespace-nowrap hover:border-muted sm:min-h-0";
const stop = (event: MouseEvent) => event.stopPropagation();

/** A ticker symbol that opens its instrument page. */
export function SymbolChip({ symbol }: { symbol: string }) {
  return (
    <Link to="/instruments/$symbol" params={{ symbol }} search={{}} onClick={stop} className={CHIP}>
      {symbol}
    </Link>
  );
}

/** A theme, by its short ref; the title (model-written) is the tooltip. */
export function ThemeChip({ theme }: { theme: ThemeRef }) {
  return (
    <Link to="/themes/$id" params={{ id: theme.id }} search={{}} onClick={stop} title={theme.title} className={cx(CHIP, "max-w-56")}>
      <Untrusted className="truncate">{theme.title}</Untrusted>
    </Link>
  );
}

/** Importance 0 to 1 as a short bar with its number. */
export function ImportanceBar({ value }: { value: number | null | undefined }) {
  if (typeof value !== "number") return <span className="font-data text-data text-muted">not scored</span>;
  return (
    <span className="inline-flex items-center gap-1.5 font-data text-data whitespace-nowrap">
      <svg width="28" height="8" viewBox="0 0 28 8" aria-hidden="true" className="shrink-0">
        <rect x="0" y="2" width="28" height="4" className="fill-raised" />
        <rect x="0" y="2" width={Math.max(1, Math.min(1, value) * 28)} height="4" className="fill-text" />
      </svg>
      <span>
        <span className="sr-only">importance </span>
        {value.toFixed(2)}
      </span>
    </span>
  );
}
