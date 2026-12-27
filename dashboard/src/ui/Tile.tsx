import type { ReactNode } from "react";
import { cx } from "./cx";
import type { GlossaryKey } from "./glossary";
import { Term } from "./Term";

interface StatTileProps {
  label: string;
  /** Explains the label from the glossary. */
  term?: GlossaryKey;
  /** The figure. */
  children: ReactNode;
  /** What it compares to, or what it is made of. */
  sub?: ReactNode;
  /** A small chart of the same figure, along the foot of the tile. */
  chart?: ReactNode;
  className?: string;
}

/** One figure on its own tile: a quiet label, a large number, one line of context. */
export function StatTile({ label, term, children, sub, chart, className }: StatTileProps) {
  return (
    <div className={cx("flex min-w-0 flex-col rounded-panel border border-line bg-surface p-pad", className)}>
      <dt className="text-data text-muted">{term ? <Term id={term}>{label}</Term> : label}</dt>
      <dd className="m-0 mt-1 font-data text-figure font-semibold tracking-[-0.02em]">{children}</dd>
      {sub && <dd className="m-0 mt-1.5 text-data text-muted">{sub}</dd>}
      {chart && <dd className="m-0 mt-auto pt-3">{chart}</dd>}
    </div>
  );
}

/** Tiles in a row that share its width evenly and wrap when a figure would no longer fit. */
export function TileRow({ label, children }: { label: string; children: ReactNode }) {
  return (
    <section aria-label={label}>
      <dl className="m-0 grid grid-cols-2 gap-gap sm:grid-cols-[repeat(auto-fit,minmax(9.5rem,1fr))]">{children}</dl>
    </section>
  );
}
