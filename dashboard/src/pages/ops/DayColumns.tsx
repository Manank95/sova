import { useState } from "react";
import { cx } from "../../ui";

export interface DayValue {
  /** "2026-12-25", a UTC day. */
  day: string;
  value: number;
  /** Said with the figure when the day is pointed at: "49 runs". */
  note?: string;
}

interface DayColumnsProps {
  /** Names the chart for screen readers. */
  label: string;
  days: readonly DayValue[];
  format: (value: number) => string;
  /** A daily limit, as a dashed line. */
  limit?: number | null;
  limitLabel?: string;
  /** What the line above the chart says while no day is pointed at. */
  summary: string;
}

const dayName = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", timeZone: "UTC" });
const named = (day: string) => dayName.format(new Date(`${day}T00:00:00Z`));

/** One column per day against an optional limit. Pointing at a day writes its figure above. */
export function DayColumns({ label, days, format, limit, limitLabel = "limit", summary }: DayColumnsProps) {
  const [at, setAt] = useState<number | null>(null);
  const top = Math.max(1e-9, limit ?? 0, ...days.map((day) => day.value)) * 1.08;
  const height = (value: number) => `${(value / top) * 100}%`;
  const day = at === null ? undefined : days[at];
  const every = Math.max(1, Math.ceil(days.length / 6));
  return (
    <div>
      <p className="m-0 mb-3 min-h-5 text-data text-muted">
        {day ? (
          <>
            <span className="text-text">{named(day.day)}</span>: <span className="font-data text-text">{format(day.value)}</span>
            {day.note && `, ${day.note}`}
          </>
        ) : (
          summary
        )}
      </p>
      <div role="img" aria-label={label} onPointerLeave={() => setAt(null)} className="relative flex h-44 items-end border-b border-line">
        {days.map((entry, index) => (
          <span key={entry.day} onPointerEnter={() => setAt(index)} onPointerDown={() => setAt(index)} className="flex h-full min-w-0 flex-1 items-end px-px">
            <span className={cx("block w-full max-w-10 bg-accent", entry.value > 0 && "min-h-0.5", at !== null && at !== index && "opacity-40")} style={{ height: height(entry.value) }} />
          </span>
        ))}
        {typeof limit === "number" && limit > 0 && (
          <span className="pointer-events-none absolute inset-x-0 border-t border-dashed border-muted" style={{ bottom: height(limit) }}>
            <span className="absolute right-0 bottom-0.5 bg-surface pl-2 text-meta text-muted">{limitLabel}</span>
          </span>
        )}
      </div>
      <div aria-hidden="true" className="mt-1.5 flex text-meta text-muted">
        {days.map((entry, index) => (
          <span key={entry.day} className="relative h-4 min-w-0 flex-1">
            {index % every === 0 && <span className="absolute left-0 whitespace-nowrap">{named(entry.day)}</span>}
          </span>
        ))}
      </div>
    </div>
  );
}
