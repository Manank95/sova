import { Link } from "@tanstack/react-router";
import type { ReactNode } from "react";
import { formatStamp } from "../../lib/format";
import { useMe } from "../../shell/MeContext";
import { hasIntelligence } from "../../shell/nav";
import { cx, EmptyState, Icon, PageHeader } from "../../ui";
import { INTEL_PAGES, intelPagesFor, type IntelPage } from "./sections";

interface IntelFrameProps {
  page: IntelPage["id"];
  /** The page heading; defaults to the sub-page's name. */
  title?: string;
  /** One line under the heading: what the page answers. */
  lead?: ReactNode;
  /** Beside the heading: what can be done on this page. */
  actions?: ReactNode;
  /** The page brings its own heading (a theme's title): none is drawn here. */
  bare?: boolean;
  children: ReactNode;
}

/**
 * The frame of every Intelligence sub-page: heading, the pages the viewer's sections unlock,
 * and a plain refusal when this page is not one of them. From 1024 px the left rail lists the
 * same pages, so the links here are for narrower screens only.
 */
export function IntelFrame({ page, title, lead, actions, bare = false, children }: IntelFrameProps) {
  const me = useMe();
  const open = intelPagesFor(me);
  const current = INTEL_PAGES.find((entry) => entry.id === page)!;
  const allowed = open.includes(current);
  // Without intelligence in the plan nothing of the engine is in the navigation (M2). The map's
  // market layer is market data, not the engine's (M6): /map still opens, from the palette or
  // a link, with that layer alone.
  const pages = hasIntelligence(me) ? open : [];
  return (
    <div className="flex flex-col gap-gap p-pad">
      {(!bare || !allowed) && <PageHeader title={title ?? current.label} lead={allowed ? lead : undefined} actions={allowed ? actions : undefined} />}
      {pages.length > 0 && (
        <nav aria-label="Intelligence" className="flex gap-1 overflow-x-auto overflow-y-hidden shadow-[inset_0_-1px_0_var(--sv-line)] lg:hidden print:hidden">
          {pages.map((entry) => (
            <Link
              key={entry.id}
              to={entry.to}
              aria-current={entry.id === page ? "page" : undefined}
              className={cx(
                "inline-flex h-10 shrink-0 items-center gap-1.5 border-b-2 px-3 text-ui whitespace-nowrap",
                entry.id === page ? "border-text font-semibold text-text" : "border-transparent text-muted hover:text-text",
              )}
            >
              <Icon name={entry.id} size={16} />
              {entry.label}
            </Link>
          ))}
        </nav>
      )}
      {allowed ? (
        children
      ) : (
        <EmptyState icon="lock" title={hasIntelligence(me) ? `${current.label} is not part of your access` : "Your plan does not include intelligence"}>
          {hasIntelligence(me) ? `The owner can grant ${sectionWords(current.sections)} with the sova users access command (in a terminal).` : "Calls, themes and news are the engine's output and are switched off for this plan. The owner can change the plan with the sova users access command (in a terminal)."}
        </EmptyState>
      )}
    </div>
  );
}

/** "the news section", "the news or themes section". */
function sectionWords(sections: readonly string[]): string {
  return `the ${sections.length > 1 ? `${sections.slice(0, -1).join(", ")} or ${sections[sections.length - 1]}` : sections[0]} section`;
}

/** Says that a plan delay applies: the view is as it stood at `until`, not now. */
export function DelayNote({ until }: { until: string | null | undefined }) {
  if (!until) return null;
  return (
    <p role="note" className="m-0 flex items-start gap-1.5 text-data text-muted">
      <Icon name="clock" size={14} className="mt-px shrink-0 text-info" />
      Your plan shows this as it stood on {formatStamp(until)}. Anything newer is left out.
    </p>
  );
}

/** The server's own remarks about a view, one per line. */
export function Notes({ notes }: { notes: readonly string[] | undefined }) {
  if (!notes || notes.length === 0) return null;
  return (
    <ul className="m-0 flex max-w-[80ch] list-none flex-col gap-1 p-0 text-data text-muted">
      {notes.map((note) => (
        <li key={note} className="flex items-start gap-1.5">
          <Icon name="info" size={14} className="mt-px shrink-0 text-muted" />
          <span className="min-w-0 break-words">{note}</span>
        </li>
      ))}
    </ul>
  );
}
