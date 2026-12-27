import { Link } from "@tanstack/react-router";
import type { AffectedOut } from "../../api/types";
import { cx } from "../../ui";

const MARK: Record<string, string> = { up: "▲", down: "▼", mixed: "◆" };
const TONE: Record<string, string> = { up: "text-gain", down: "text-loss" };

/** Instruments the analysis expects to move (or, for outliers, that did not move as the
 * story says they should), each with the analyst's reason. The reason is model-written. */
export function Instruments({ items, label }: { items: readonly AffectedOut[]; label: string }) {
  return (
    <ul aria-label={label} className="m-0 flex list-none flex-col divide-y divide-line p-0">
      {items.map((item, index) => (
        <li key={`${index}:${item.symbol}`} className="py-item first:pt-0 last:pb-0">
          <span className="flex items-baseline justify-between gap-3">
            <Link to="/instruments/$symbol" params={{ symbol: item.symbol }} search={{}} className="text-ui font-semibold break-all hover:underline hover:underline-offset-4">
              {item.symbol}
            </Link>
            <span className="shrink-0 text-data">
              <span aria-hidden="true" className={cx("mr-1 text-meta", TONE[item.direction] ?? "text-muted")}>
                {MARK[item.direction] ?? "◆"}
              </span>
              {item.direction}
            </span>
          </span>
          <p className="m-0 mt-0.5 text-data break-words text-muted">{item.why || "no reason given"}</p>
        </li>
      ))}
    </ul>
  );
}
