import { Link } from "@tanstack/react-router";
import type { ReportEntry } from "../../api/types";
import { reportDay, sizeWords } from "./reportRef";

const ROW = "grid grid-cols-[minmax(0,1fr)] gap-x-4 gap-y-0.5 px-pad py-item sm:grid-cols-[10.5rem_minmax(0,1fr)_auto] sm:items-baseline";

/** Reports of one kind, newest first: the date, market and variant where the report has
 * them, and its first heading (written by our own report writer). A report over the size the
 * API sends is listed without a link. */
export function ReportList({ items, label }: { items: readonly ReportEntry[]; label: string }) {
  return (
    <ul aria-label={label} className="m-0 flex list-none flex-col divide-y divide-line p-0">
      {items.map((entry) => {
        const cells = (
          <>
            <span className="font-data text-data whitespace-nowrap">
              {reportDay(entry.date)}
              {entry.market && <span className="text-muted">, {entry.market}</span>}
            </span>
            <span className="min-w-0 text-ui break-words">
              {entry.title}
              {entry.variant && <span className="text-muted"> ({entry.variant})</span>}
            </span>
            <span className="font-data text-data whitespace-nowrap text-muted">
              {sizeWords(entry.size_bytes)}
              {entry.too_large && ", too large to show here"}
            </span>
          </>
        );
        return (
          <li key={entry.id}>
            {entry.too_large ? (
              // Listed so the file is not a mystery; the API refuses to send it, so no link.
              <div data-too-large className={`${ROW} text-muted`}>{cells}</div>
            ) : (
              <Link to="/reports/$kind/$date" params={{ kind: entry.kind, date: entry.date }} search={{ market: entry.market ?? undefined, variant: entry.variant ?? undefined }} className={`${ROW} hover:bg-raised`}>
                {cells}
              </Link>
            )}
          </li>
        );
      })}
    </ul>
  );
}
