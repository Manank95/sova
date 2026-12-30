import { Link } from "@tanstack/react-router";
import type { ReactNode } from "react";
import { Icon } from "./Icon";

export interface Crumb {
  label: string;
  /** An address inside the dashboard, with its query: "/reports?kind=long_term_screen". */
  to: string;
}

interface PageHeaderProps {
  title: ReactNode;
  /** One sentence: what the page answers. */
  lead?: ReactNode;
  /** The pages above this one, outermost first. The page itself is the title, not a crumb. */
  crumbs?: readonly Crumb[];
  /** Facts about the thing on the page: a status, an id, when it was written. */
  meta?: ReactNode;
  actions?: ReactNode;
}

/** The top of every page: where you are, what it is, what you can do here. */
export function PageHeader({ title, lead, crumbs, meta, actions }: PageHeaderProps) {
  return (
    <header className="flex flex-wrap items-end gap-x-6 gap-y-3">
      <div className="min-w-0 grow basis-full sm:basis-0">
        {crumbs && crumbs.length > 0 && <Breadcrumbs crumbs={crumbs} />}
        <h1 className="m-0 text-title font-semibold tracking-[-0.01em] text-balance break-words">{title}</h1>
        {lead && <p className="m-0 mt-1 max-w-[80ch] text-ui text-muted">{lead}</p>}
        {meta && <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-data text-muted">{meta}</div>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2 print:hidden">{actions}</div>}
    </header>
  );
}

export function Breadcrumbs({ crumbs }: { crumbs: readonly Crumb[] }) {
  return (
    <nav aria-label="Breadcrumb" className="mb-1.5 print:hidden">
      <ol className="m-0 flex list-none flex-wrap items-center gap-1 p-0 text-data text-muted">
        {crumbs.map((crumb, index) => {
          const [path, query] = crumb.to.split("?");
          return (
            <li key={crumb.to} className="inline-flex items-center gap-1">
              {index === 0 && <Icon name="chevronLeft" size={14} />}
              {index > 0 && <Icon name="chevronRight" size={14} />}
              <Link to={path} search={query ? Object.fromEntries(new URLSearchParams(query)) : undefined} className="py-0.5 hover:text-text hover:underline hover:underline-offset-4">
                {crumb.label}
              </Link>
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
