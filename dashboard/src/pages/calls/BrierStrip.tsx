import type { BaselineStat } from "../../api/types";

interface BrierStripProps {
  /** The row's own mean Brier; null when nothing is scored. */
  brier: number | null;
  /** What always answering 0.5 scores (0.25, stated by the API). */
  reference: number;
  baselines: readonly BaselineStat[];
  /** Who the row is, for the accessible name. */
  subject: string;
}

/** The right edge of the scale: a Brier past it is drawn at the edge. */
const SCALE_MAX = 0.4;
const W = 120;
const H = 18;
const x = (value: number) => 2 + (Math.min(SCALE_MAX, Math.max(0, value)) / SCALE_MAX) * (W - 4);

/**
 * One row's Brier on a 0 to 0.4 scale: a tick at the reference, a filled dot for the row and
 * a hollow diamond per baseline. Further left is better. The numbers sit beside it in the
 * table; the strip only makes the distances visible. Own SVG on token utilities.
 */
export function BrierStrip({ brier, reference, baselines, subject }: BrierStripProps) {
  const scored = baselines.filter((baseline): baseline is BaselineStat & { brier: number } => typeof baseline.brier === "number");
  const words = [
    brier === null ? `${subject}: nothing scored` : `${subject}: Brier ${brier.toFixed(3)}`,
    `reference ${reference.toFixed(2)}`,
    ...scored.map((baseline) => `${baseline.label} ${baseline.brier.toFixed(3)}`),
    "lower is better",
  ].join("; ");
  return (
    <svg viewBox={`0 0 ${W} ${H}`} width={W} height={H} role="img" aria-label={words} className="block shrink-0">
      <line x1="2" x2={W - 2} y1={H / 2} y2={H / 2} className="stroke-line" />
      <line data-role="reference" x1={x(reference)} x2={x(reference)} y1="2" y2={H - 2} strokeWidth="1.5" strokeDasharray="2 2" className="stroke-muted" />
      {scored.map((baseline) => {
        const cx = x(baseline.brier);
        return (
          <path key={baseline.key} data-role="baseline" d={`M${cx} ${H / 2 - 4.5}l4.5 4.5-4.5 4.5-4.5-4.5z`} fill="none" strokeWidth="1.5" className="stroke-text">
            <title>{`${baseline.label}: ${baseline.brier.toFixed(3)}`}</title>
          </path>
        );
      })}
      {brier !== null && <circle data-role="own" cx={x(brier)} cy={H / 2} r="4" strokeWidth="1.5" className="fill-accent stroke-surface" />}
    </svg>
  );
}

/** What the marks of the strip mean, once, above the table. */
export function BrierLegend({ reference }: { reference: number }) {
  return (
    <p className="m-0 flex flex-wrap items-center gap-x-4 gap-y-1 text-data text-muted">
      <span className="inline-flex items-center gap-1.5">
        <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
          <circle cx="5" cy="5" r="4" className="fill-accent" />
        </svg>
        this row
      </span>
      <span className="inline-flex items-center gap-1.5">
        <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
          <path d="M5 1l4 4-4 4-4-4z" fill="none" strokeWidth="1.5" className="stroke-text" />
        </svg>
        its baseline
      </span>
      <span className="inline-flex items-center gap-1.5">
        <svg width="4" height="12" viewBox="0 0 4 12" aria-hidden="true">
          <line x1="2" x2="2" y1="0" y2="12" strokeWidth="1.5" strokeDasharray="2 2" className="stroke-muted" />
        </svg>
        {reference.toFixed(2)}, what always saying 50% scores
      </span>
      <span>Brier runs 0 to 0.4 left to right; lower is better.</span>
    </p>
  );
}
