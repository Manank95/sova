import type { ReactNode } from "react";
import { cx } from "./cx";

interface PanelProps {
  title: ReactNode;
  /** Short context beside the title: a count, an as-of time. */
  meta?: ReactNode;
  /** One plain sentence under the title: what this is and how to read it. */
  hint?: ReactNode;
  actions?: ReactNode;
  /** Remove the body padding, for a table or list that runs edge to edge. */
  flush?: boolean;
  className?: string;
  children: ReactNode;
}

/** A titled region of a page. Hierarchy comes from the surface step, not from a shadow. */
export function Panel({ title, meta, hint, actions, flush = false, className, children }: PanelProps) {
  return (
    <section className={cx("flex min-w-0 flex-col rounded-panel border border-line bg-surface", className)}>
      {/* Wraps: on a narrow panel the actions go under the title instead of widening the page. */}
      <header className="flex flex-wrap items-center gap-x-gap gap-y-2 px-pad pt-3 pb-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-baseline gap-x-2.5">
            <h2 className="m-0 text-ui font-semibold">{title}</h2>
            {meta && <span className="text-data text-muted">{meta}</span>}
          </div>
          {hint && <p className="m-0 mt-0.5 text-data text-muted">{hint}</p>}
        </div>
        {actions && <div className="ml-auto flex max-w-full flex-wrap items-center gap-2">{actions}</div>}
      </header>
      <div className={cx("min-h-0 min-w-0 flex-1", flush ? "border-t border-line" : "px-pad pb-pad")}>{children}</div>
    </section>
  );
}
