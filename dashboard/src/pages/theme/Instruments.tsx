import { Link } from "@tanstack/react-router";
import type { AffectedOut } from "../../api/types";

const MARK: Record<string, string> = { up: "▲", down: "▼", mixed: "◆" };

/** Instruments the analysis expects to move (or, for outliers, that did not move as the
 * story says they should), each with the analyst's reason. The reason is model-written. */
export function Instruments({ items, label }: { items: readonly AffectedOut[]; label: string }) {
  return (
    <ul aria-label={label} className="m-0 flex list-none flex-col divide-y divide-line p-0">
      {items.map((item, index) => (
        <li key={`${index}:${item.symbol}`} className="grid grid-cols-[6.5rem_minmax(0,1fr)] gap-x-3 py-1.5 first:pt-0 last:pb-0">
          <span className="flex flex-col font-data text-data">
            <Link to="/instruments/$symbol" params={{ symbol: item.symbol }} search={{}} className="font-ui text-ui font-semibold break-all underline decoration-line underline-offset-2 hover:decoration-text">
              {item.symbol}
            </Link>
            <span className="text-muted">
              <span aria-hidden="true">{MARK[item.direction] ?? "◆"}</span> {item.direction}
            </span>
          </span>
          <p className="m-0 text-ui break-words text-muted">{item.why || "no reason given"}</p>
        </li>
      ))}
    </ul>
  );
}
