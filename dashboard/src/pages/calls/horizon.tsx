import type { PredictionRow } from "../../api/types";
import { formatShortStamp, formatSpan, formatStamp } from "../../lib/format";
import { useNow } from "../../lib/useNow";

/** "in 3h 05m" before the horizon; after it, how long the call has waited to be scored. */
export function horizonText(horizonEnd: string, now: number): string {
  const delta = new Date(horizonEnd).getTime() - now;
  if (delta >= 1000) return `in ${formatSpan(delta)}`;
  if (delta > -1000) return "at its horizon now";
  return `${formatSpan(-delta)} past its horizon`;
}

/** An open call counts down live; any other shows when its horizon ended. */
export function Horizon({ row }: { row: Pick<PredictionRow, "status" | "horizon_end"> }) {
  const now = useNow();
  return (
    <time dateTime={row.horizon_end} title={formatStamp(row.horizon_end)} className="whitespace-nowrap">
      {row.status === "open" ? horizonText(row.horizon_end, now) : formatShortStamp(row.horizon_end)}
    </time>
  );
}
