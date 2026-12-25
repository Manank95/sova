import type { AttentionOut } from "../../api/types";
import { formatDate, formatShortStamp } from "../../lib/format";
import { attentionWords } from "../themes/words";

const W = 320;
const H = 84;
const PAD = { top: 8, right: 8, bottom: 14, left: 40 };
/** Two axis labels need this much vertical room between them not to touch. */
const LABEL_GAP = 12;

type Read = AttentionOut & { fetched_at: string };

const STATE_WORD: Record<string, string> = { ok: "with a number", empty: "answered with no coverage", throttled: "throttled", error: "failed" };

/**
 * Coverage against the theme's own trailing average over the stored readings, oldest first.
 * A reading without a number (empty, throttled, failed) is a hollow square on the baseline,
 * never a zero on the line. Own SVG; the counts are also given in words.
 */
function Chart({ series }: { series: readonly Read[] }) {
  const times = series.map((reading) => new Date(reading.fetched_at).getTime());
  const first = Math.min(...times);
  const span = Math.max(1, Math.max(...times) - first);
  const ok = series.filter((reading): reading is Read & { coverage_ratio: number } => reading.status === "ok" && typeof reading.coverage_ratio === "number");
  const top = Math.max(2, ...ok.map((reading) => reading.coverage_ratio)) * 1.1;
  const x = (reading: Read) => PAD.left + ((new Date(reading.fetched_at).getTime() - first) / span) * (W - PAD.left - PAD.right);
  const y = (ratio: number) => H - PAD.bottom - (ratio / top) * (H - PAD.bottom - PAD.top);
  const counts = new Map<string, number>();
  for (const reading of series) counts.set(reading.status, (counts.get(reading.status) ?? 0) + 1);
  const summary = [...counts].map(([status, n]) => `${n} ${STATE_WORD[status] ?? status}`).join(", ");
  return (
    <figure className="m-0 flex flex-col gap-1">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`GDELT coverage against its own average, ${formatDate(series[0]!.fetched_at)} to ${formatDate(series[series.length - 1]!.fetched_at)}: ${series.length} readings, ${summary}`} className="w-full max-w-xl font-data text-data">
        <line x1={PAD.left} x2={W - PAD.right} y1={y(0)} y2={y(0)} className="stroke-line" />
        <line x1={PAD.left} x2={W - PAD.right} y1={y(1)} y2={y(1)} strokeDasharray="3 3" className="stroke-muted" />
        {/* Axis labels: 0 always; the top of the scale; "1x" only where it has room between. */}
        <text x={PAD.left - 10} y={y(0)} dy="0.32em" textAnchor="end" className="fill-muted">0</text>
        <text data-role="top" x={PAD.left - 10} y={y(top)} dy="0.7em" textAnchor="end" className="fill-muted">{`${top.toFixed(top < 10 ? 1 : 0)}x`}</text>
        {y(0) - y(1) >= LABEL_GAP && y(1) - y(top) >= LABEL_GAP + 6 && (
          <text data-role="one" x={PAD.left - 10} y={y(1)} dy="0.32em" textAnchor="end" className="fill-muted">1x</text>
        )}
        {ok.length > 1 && <polyline fill="none" strokeWidth="1.5" strokeLinejoin="round" points={ok.map((reading) => `${x(reading).toFixed(1)},${y(reading.coverage_ratio).toFixed(1)}`).join(" ")} className="stroke-accent" />}
        {series.map((reading, index) =>
          reading.status === "ok" && typeof reading.coverage_ratio === "number" ? (
            <circle key={`${index}:${reading.fetched_at}`} data-role="reading" cx={x(reading)} cy={y(reading.coverage_ratio)} r="2.5" className="fill-accent">
              <title>{`${formatShortStamp(reading.fetched_at)}: ${attentionWords(reading)}`}</title>
            </circle>
          ) : (
            <rect key={`${index}:${reading.fetched_at}`} data-role="no-number" x={x(reading) - 2.5} y={y(0) - 2.5} width="5" height="5" fill="none" strokeWidth="1.25" className="stroke-muted">
              <title>{`${formatShortStamp(reading.fetched_at)}: ${attentionWords(reading)}`}</title>
            </rect>
          ),
        )}
      </svg>
      <figcaption className="text-data text-muted">
        {series.length} readings: {summary}. The dashed line is the theme's own average coverage; a hollow square is a reading with no number.
      </figcaption>
    </figure>
  );
}

/** The latest GDELT reading in words, the keywords it asked with, and the series. */
export function AttentionPanel({ attention, series }: { attention: AttentionOut; series: readonly AttentionOut[] }) {
  const words = attentionWords(attention);
  const read = series.filter((reading): reading is Read => typeof reading.fetched_at === "string");
  return (
    <div className="grid gap-x-10 gap-y-4 @min-[56rem]:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
      <div className="flex flex-col gap-2">
      <p className="m-0 text-ui break-words">
        {words.charAt(0).toUpperCase() + words.slice(1)}
        {attention.fetched_at && <span className="text-muted">, read {formatShortStamp(attention.fetched_at)}</span>}
      </p>
      {attention.query && (
        <p className="m-0 font-data text-data break-words text-muted">
          Asked with our keywords: {attention.query}
        </p>
      )}
      <p className="m-0 max-w-measure text-data text-muted">GDELT is a public index of the world's news. Coverage is measured against the theme's own weekly average, so 2x means twice as much is being written as usual.</p>
      </div>
      {read.length > 0 && <Chart series={read} />}
    </div>
  );
}
