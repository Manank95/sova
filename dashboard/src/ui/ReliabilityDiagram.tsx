export interface ReliabilityBin {
  /** The bin's range as text: "0.6-0.8". */
  bucket: string;
  n: number;
  /** Mean stated probability of the calls in the bin, 0 to 1. */
  predicted: number;
  /** Share of them that came true, 0 to 1. */
  observed: number;
}

interface ReliabilityDiagramProps {
  bins: readonly ReliabilityBin[];
  /** Who made the calls, for the accessible name. */
  subject: string;
}

const SIZE = 260;
const PAD = { top: 16, right: 12, bottom: 34, left: 54 };
const TICKS = [0, 0.25, 0.5, 0.75, 1];

/**
 * Stated probability against what happened, one dot per bin with its count, and the diagonal
 * where a perfectly calibrated forecaster would sit. Bins with no scored calls are not drawn
 * (there is nothing observed to place); the list beside the plot names them. Own SVG.
 */
export function ReliabilityDiagram({ bins, subject }: ReliabilityDiagramProps) {
  const filled = bins.filter((bin) => bin.n > 0);
  // Probabilities 0 to 1 onto the plot box: two linear maps.
  const x = (p: number) => PAD.left + p * (SIZE - PAD.right - PAD.left);
  const y = (p: number) => SIZE - PAD.bottom - p * (SIZE - PAD.bottom - PAD.top);
  const most = Math.max(1, ...filled.map((bin) => bin.n));
  const radius = (n: number) => 4 + 5 * Math.sqrt(n / most);
  // Count labels sit above their dot; one that would land on a label already placed (two
  // bins close together) goes below its dot instead.
  const placed: { x: number; y: number }[] = [];
  const labels = [...filled]
    .sort((a, b) => a.predicted - b.predicted)
    .map((bin) => {
      const cx = x(bin.predicted);
      const r = radius(bin.n);
      const cy = y(bin.observed);
      // Above the dot, else below it, else one more line out on either side: the first place
      // no earlier label occupies.
      const spots = [cy - r - 4, cy + r + 11, cy - r - 17, cy + r + 24, cy - r - 30, cy + r + 37];
      const free = spots.find((spot) => !placed.some((other) => Math.abs(other.x - cx) < 30 && Math.abs(other.y - spot) < 12));
      const at = { x: cx, y: free ?? spots[0]! };
      placed.push(at);
      return { bucket: bin.bucket, ...at };
    });
  const labelOf = (bucket: string) => labels.find((label) => label.bucket === bucket)!;
  const summary = filled.map((bin) => `${bin.bucket}: predicted ${bin.predicted.toFixed(2)}, observed ${bin.observed.toFixed(2)}, ${bin.n} calls`).join("; ");

  return (
    <div className="flex flex-wrap items-start gap-x-6 gap-y-3">
      <svg
        viewBox={`0 0 ${SIZE} ${SIZE}`}
        role="img"
        aria-label={`Reliability of ${subject}. ${summary || "No scored calls yet."}`}
        className="w-full max-w-72 shrink-0 font-data text-data"
      >
        {TICKS.map((tick) => (
          <g key={tick}>
            <line x1={x(0)} x2={x(1)} y1={y(tick)} y2={y(tick)} className="stroke-line" strokeDasharray={tick === 0 ? undefined : "2 3"} />
            <text x={x(0) - 6} y={y(tick)} dy="0.32em" textAnchor="end" className="fill-muted">
              {tick.toFixed(2)}
            </text>
            <text x={x(tick)} y={y(0) + 17} textAnchor="middle" className="fill-muted">
              {tick.toFixed(2)}
            </text>
          </g>
        ))}
        <line x1={x(0)} x2={x(0)} y1={y(0)} y2={y(1)} className="stroke-line" />
        <line data-role="diagonal" x1={x(0)} y1={y(0)} x2={x(1)} y2={y(1)} className="stroke-muted" strokeDasharray="4 3" />
        <text x={x(0.5)} y={SIZE - 4} textAnchor="middle" className="fill-muted">
          stated probability
        </text>
        {/* Clear of the tick labels, which end 6 px left of the axis. */}
        <text transform={`translate(10 ${y(0.5)}) rotate(-90)`} textAnchor="middle" className="fill-muted">
          came true
        </text>
        {filled.map((bin) => (
          <g key={bin.bucket} data-role="bin">
            <title>{`${bin.bucket}: predicted ${bin.predicted.toFixed(2)}, observed ${bin.observed.toFixed(2)}, n = ${bin.n}`}</title>
            <circle cx={x(bin.predicted)} cy={y(bin.observed)} r={radius(bin.n)} strokeWidth="2" className="fill-accent stroke-surface" />
            <text data-role="count" x={labelOf(bin.bucket).x} y={labelOf(bin.bucket).y} textAnchor="middle" className="fill-text">
              n {bin.n}
            </text>
          </g>
        ))}
      </svg>
      <table className="border-collapse font-data text-data">
        <caption className="pb-1 text-left text-muted">Dots on the dashed line are calibrated; below it the calls were overconfident.</caption>
        <thead>
          <tr className="text-muted">
            <th scope="col" className="pr-4 text-left font-normal">Stated</th>
            <th scope="col" className="pr-4 text-right font-normal">Calls</th>
            <th scope="col" className="pr-4 text-right font-normal">Mean stated</th>
            <th scope="col" className="text-right font-normal">Came true</th>
          </tr>
        </thead>
        <tbody>
          {bins.map((bin) => (
            <tr key={bin.bucket} className="border-t border-line">
              <th scope="row" className="py-0.5 pr-4 text-left font-normal">{bin.bucket}</th>
              <td className="pr-4 text-right">{bin.n}</td>
              <td className="pr-4 text-right">{bin.n > 0 ? bin.predicted.toFixed(2) : <span className="text-muted">none</span>}</td>
              <td className="text-right">{bin.n > 0 ? bin.observed.toFixed(2) : <span className="text-muted">none</span>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
