import { Link } from "@tanstack/react-router";
import type { MouseEvent } from "react";
import type { ThemeRef } from "../../api/types";
import { cx, Untrusted } from "../../ui";
import { IMPORTANT, outOf100 } from "./words";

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

/** Importance as a number out of 100 over a short bar. From 60, where research opens, both are
 * strong; below it they step back. */
export function Score({ value }: { value: number | null | undefined }) {
  if (typeof value !== "number") return <span className="text-data leading-tight text-muted">not scored</span>;
  const strong = value >= IMPORTANT;
  const points = outOf100(value);
  return (
    <span title={`Importance ${points} out of 100`} className="inline-flex w-10 flex-col gap-1">
      <span className={cx("text-title leading-none tabular-nums", strong ? "font-semibold" : "font-normal text-muted")}>
        <span className="sr-only">importance </span>
        {points}
      </span>
      <span aria-hidden="true" className="block h-1 bg-raised">
        <span className={cx("block h-full", strong ? "bg-accent" : "bg-muted")} style={{ width: `${points}%` }} />
      </span>
    </span>
  );
}

/** The same figure in one line, for a table cell or a line of facts. */
export function ImportanceBar({ value }: { value: number | null | undefined }) {
  if (typeof value !== "number") return <span className="text-data text-muted">not scored</span>;
  const strong = value >= IMPORTANT;
  const points = outOf100(value);
  return (
    <span className="inline-flex items-center gap-2 text-data whitespace-nowrap">
      <span className={cx("tabular-nums", strong && "font-semibold")}>
        <span className="sr-only">importance </span>
        {points}
      </span>
      <span aria-hidden="true" className="block h-1 w-10 bg-raised">
        <span className={cx("block h-full", strong ? "bg-accent" : "bg-muted")} style={{ width: `${points}%` }} />
      </span>
    </span>
  );
}
