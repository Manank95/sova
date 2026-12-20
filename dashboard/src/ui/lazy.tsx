import { lazy, Suspense } from "react";
import type { MarkdownProps } from "./Markdown";
import { Skeleton } from "./states";
import type { TimeChartProps } from "./TimeChart";

// Heavy pieces behind import(): each is its own chunk, fetched by the screen that shows it.
const TimeChartImpl = lazy(() => import("./TimeChart"));
const MarkdownImpl = lazy(() => import("./Markdown"));

export type { ChartCandle, ChartMarker, ChartPoint, ChartSeries, ChartTone } from "./TimeChart";

/** `ui/TimeChart`, loaded when first shown; a block of the same height holds its place. */
export function TimeChart(props: TimeChartProps) {
  return (
    <Suspense
      fallback={
        <div role="status" style={{ height: props.height ?? 320 }}>
          <span className="sr-only">Loading the chart</span>
          <Skeleton className="size-full" />
        </div>
      }
    >
      <TimeChartImpl {...props} />
    </Suspense>
  );
}

/** `ui/Markdown`, loaded when first shown. */
export function Markdown(props: MarkdownProps) {
  return (
    <Suspense
      fallback={
        <div role="status">
          <span className="sr-only">Loading the document</span>
          <Skeleton className="h-40 w-full max-w-measure" />
        </div>
      }
    >
      <MarkdownImpl {...props} />
    </Suspense>
  );
}
