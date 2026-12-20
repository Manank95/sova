import type { ExposureBar } from "../../api/types";
import { formatPct } from "../../lib/format";
import { CapBar, MoneyText, StatusDot } from "../../ui";

/** The bar is measured the way its cap is: a share of initial capital, or of equity. */
const measured = (bar: ExposureBar) => (bar.cap_basis === "capital" ? bar.pct_of_capital : bar.pct) ?? 0;

/** What the bar counts. It can read 0 while positions are listed beside it. */
export const EXPOSURE_NOTE =
  "The exposure bar counts money held or pending through a theme's own calls, which is what the news-theme cap limits. A position tied to a theme only because it holds an affected instrument is listed on the theme page and is not in the bar, so a bar can read 0% beside listed positions.";

/** A theme's call-linked exposure against the news-theme cap, with the figures beside it. */
export function ThemeExposure({ bar }: { bar: ExposureBar }) {
  const value = measured(bar);
  const cap = bar.cap_pct;
  const words = `Call-linked exposure ${formatPct(value, 1)}${cap === null ? ", no cap" : ` against a cap of ${formatPct(cap, 1)}`}${bar.over ? ", over the cap" : ""}`;
  return (
    <span className="flex min-w-36 items-center gap-2 font-data text-data whitespace-nowrap" title={bar.detail ? `${words}. Counts ${bar.detail}.` : words}>
      <span className="mr-1 w-20 shrink-0">
        <CapBar value={value} cap={cap} scaleMax={Math.max(value, cap ?? 0, 1) * 1.3} over={bar.over} label={words} />
      </span>
      {bar.over && <StatusDot tone="fault" shape="alert" label="over the cap" />}
      {formatPct(value, 1)}
      <MoneyText value={bar.exposure} className="text-muted" />
    </span>
  );
}
