import type { ReactNode } from "react";
import { cx } from "./cx";

interface PanelProps {
  title: string;
  /** Short context beside the title: a count, an as-of time. */
  meta?: ReactNode;
  actions?: ReactNode;
  /** Remove the body padding, for a table or list that runs edge to edge. */
  flush?: boolean;
  className?: string;
  children: ReactNode;
}

/** A titled region of a page. Hierarchy comes from the surface step, not from a shadow. */
export function Panel({ title, meta, actions, flush = false, className, children }: PanelProps) {
  return (
    <section className={cx("flex min-w-0 flex-col rounded-panel border border-line bg-surface", className)}>
      {/* Wraps: on a narrow panel the actions go under the title instead of widening the page. */}
      <header className="flex min-h-row flex-wrap items-center gap-x-gap gap-y-1 border-b border-line px-pad py-1">
        <h2 className="text-ui font-semibold">{title}</h2>
        {meta && <span className="text-data text-muted">{meta}</span>}
        {actions && <div className="ml-auto flex max-w-full flex-wrap items-center gap-1">{actions}</div>}
      </header>
      <div className={cx("min-h-0 min-w-0 flex-1", !flush && "p-pad")}>{children}</div>
    </section>
  );
}
