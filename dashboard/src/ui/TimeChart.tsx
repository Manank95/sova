import {
  AreaSeries,
  CandlestickSeries,
  createChart,
  createSeriesMarkers,
  LineSeries,
  LineStyle,
  type IChartApi,
  type ISeriesApi,
  type SeriesMarker,
  type SeriesType,
  type Time,
  type UTCTimestamp,
} from "lightweight-charts";
import { useEffect, useRef } from "react";

/** Which token paints a series. Text stays in the text inks; only marks take these. */
export type ChartTone = "accent" | "text" | "gain" | "loss";

export interface ChartPoint {
  t: string;
  value: number;
}

export interface ChartCandle {
  t: string;
  open: number;
  high: number;
  low: number;
  close: number;
}

export interface ChartMarker {
  t: string;
  /** A buy sits under the bar pointing up, a sell above it pointing down. */
  side: "buy" | "sell";
  text?: string;
}

interface SeriesBase {
  id: string;
  /** 0 is the main pane; 1 is the smaller pane under it (drawdown). */
  pane?: 0 | 1;
  /** How values read on the axis and crosshair. */
  unit: "percent" | "price";
  markers?: readonly ChartMarker[];
}

export type ChartSeries =
  | (SeriesBase & { kind: "line"; tone: ChartTone; dashed?: boolean; points: readonly ChartPoint[] })
  | (SeriesBase & { kind: "area"; tone: ChartTone; points: readonly ChartPoint[] })
  | (SeriesBase & { kind: "candles"; candles: readonly ChartCandle[] });

export interface TimeChartProps {
  /** What the chart shows, for screen readers. The legend and figures live outside it. */
  label: string;
  series: readonly ChartSeries[];
  /** Intraday bars: the axis shows clock time in the viewer's zone. Daily data shows dates. */
  intraday?: boolean;
  height?: number;
}

const TOKEN: Record<ChartTone, string> = { accent: "--sv-accent", text: "--sv-text", gain: "--sv-gain", loss: "--sv-loss" };

/** The theme's variables as they are right now; read at render time, never stored. */
function readTheme() {
  const style = getComputedStyle(document.documentElement);
  const token = (name: string) => style.getPropertyValue(name).trim();
  return {
    text: token("--sv-text"),
    muted: token("--sv-muted"),
    line: token("--sv-line"),
    surface: token("--sv-surface"),
    gain: token("--sv-gain"),
    loss: token("--sv-loss"),
    font: token("--sv-font-data"),
    tone: (tone: ChartTone) => token(TOKEN[tone]),
  };
}

/** Daily data is keyed by its UTC date; intraday by the clock shifted into the viewer's zone
 * (the chart library draws every timestamp as UTC). */
function timeOf(iso: string, intraday: boolean): Time {
  if (!intraday) return iso.slice(0, 10);
  const date = new Date(iso);
  return (Math.floor(date.getTime() / 1000) - date.getTimezoneOffset() * 60) as UTCTimestamp;
}

/** Ascending and one row per time (the last wins), as the chart library requires. */
function ordered<T extends { time: Time }>(rows: T[]): T[] {
  const byTime = new Map<string, T>();
  for (const row of rows) byTime.set(String(row.time), row);
  return [...byTime.values()].sort((a, b) => (typeof a.time === "number" && typeof b.time === "number" ? a.time - b.time : String(a.time).localeCompare(String(b.time))));
}

/** A six-digit hex colour with an alpha byte appended; any other colour form is left solid. */
function faded(colour: string, alpha: string): string {
  return colour.length === 7 ? `${colour}${alpha}` : colour;
}

const percent = { type: "custom" as const, minMove: 0.01, formatter: (value: number) => `${value.toFixed(2)}%` };

function styleSeries(api: ISeriesApi<SeriesType>, spec: ChartSeries, theme: ReturnType<typeof readTheme>): void {
  if (spec.kind === "candles") {
    api.applyOptions({ upColor: theme.gain, downColor: theme.loss, borderUpColor: theme.gain, borderDownColor: theme.loss, wickUpColor: theme.gain, wickDownColor: theme.loss });
  } else if (spec.kind === "line") {
    api.applyOptions({ color: theme.tone(spec.tone) });
  } else {
    const colour = theme.tone(spec.tone);
    api.applyOptions({ lineColor: colour, topColor: faded(colour, "1f"), bottomColor: faded(colour, "66") });
  }
}

function markersOf(spec: ChartSeries, intraday: boolean, theme: ReturnType<typeof readTheme>): SeriesMarker<Time>[] {
  return ordered(
    (spec.markers ?? []).map((marker) => ({
      time: timeOf(marker.t, intraday),
      position: marker.side === "buy" ? ("belowBar" as const) : ("aboveBar" as const),
      shape: marker.side === "buy" ? ("arrowUp" as const) : ("arrowDown" as const),
      color: theme.text,
      text: marker.text,
    })),
  );
}

function chartOptions(theme: ReturnType<typeof readTheme>, intraday: boolean) {
  return {
    autoSize: true,
    // The wheel and an up-or-down swipe over a chart belong to the page; the chart still pans by dragging.
    handleScroll: { mouseWheel: false, vertTouchDrag: false },
    handleScale: { mouseWheel: false },
    // The locale the browser actually resolved: `navigator.language` can be a tag Intl rejects.
    localization: { locale: Intl.DateTimeFormat().resolvedOptions().locale },
    // The TradingView attribution mark stays on: the licence asks for it (plan §3).
    layout: {
      background: { color: "transparent" },
      textColor: theme.muted,
      fontFamily: theme.font, // tokens-allow(font): the chart library's option name; the value is --sv-font-data
      fontSize: 12,
      attributionLogo: true,
      panes: { separatorColor: theme.line },
    },
    grid: { vertLines: { visible: false }, horzLines: { color: theme.line, style: LineStyle.Dotted } },
    rightPriceScale: { borderVisible: false },
    timeScale: { borderColor: theme.line, timeVisible: intraday, secondsVisible: false },
    crosshair: { vertLine: { color: theme.muted, labelBackgroundColor: theme.line }, horzLine: { color: theme.muted, labelBackgroundColor: theme.line } },
  };
}

/**
 * A time series drawn by TradingView's lightweight-charts: lines, an area, or candles, with an
 * optional second pane and fill markers. One value axis per pane. Colours and the font are
 * read from the theme's CSS variables when the chart is drawn and again whenever a root
 * `data-*` attribute changes, so the chart follows the mode, palette and font switches.
 * Loaded on demand (`ui/lazy`), never with the first page.
 */
export default function TimeChart({ label, series, intraday = false, height = 320 }: TimeChartProps) {
  const host = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const element = host.current;
    if (!element) return;
    let theme = readTheme();
    const chart: IChartApi = createChart(element, chartOptions(theme, intraday));
    const built = series.map((spec) => {
      const pane = spec.pane ?? 0;
      const priceFormat = spec.unit === "percent" ? percent : undefined;
      const common = { priceFormat, priceLineVisible: false, lastValueVisible: true };
      let api: ISeriesApi<SeriesType>;
      if (spec.kind === "candles") {
        api = chart.addSeries(CandlestickSeries, common, pane);
        api.setData(ordered(spec.candles.map((bar) => ({ time: timeOf(bar.t, intraday), open: bar.open, high: bar.high, low: bar.low, close: bar.close }))));
      } else {
        const data = ordered(spec.points.map((point) => ({ time: timeOf(point.t, intraday), value: point.value })));
        api =
          spec.kind === "line"
            ? chart.addSeries(LineSeries, { ...common, lineWidth: spec.dashed ? 1 : 2, lineStyle: spec.dashed ? LineStyle.Dashed : LineStyle.Solid }, pane)
            : chart.addSeries(AreaSeries, { ...common, lineWidth: 1, invertFilledArea: true }, pane);
        api.setData(data);
      }
      styleSeries(api, spec, theme);
      const markers = spec.markers?.length ? createSeriesMarkers(api, markersOf(spec, intraday, theme)) : null;
      return { spec, api, markers };
    });
    const lower = chart.panes()[1];
    if (lower) {
      chart.panes()[0]?.setStretchFactor(3);
      lower.setStretchFactor(1);
    }
    chart.timeScale().fitContent();
    // A new width (the chat dock, the rail, the window) shows the whole range again.
    let width = element.clientWidth;
    let frame = 0;
    const refit = new ResizeObserver(() => {
      if (element.clientWidth === width) return;
      width = element.clientWidth;
      cancelAnimationFrame(frame);
      // After the chart's own observer has resized it.
      frame = requestAnimationFrame(() => chart.timeScale().fitContent());
    });
    refit.observe(element);

    const retheme = new MutationObserver(() => {
      theme = readTheme();
      chart.applyOptions(chartOptions(theme, intraday));
      for (const { spec, api, markers } of built) {
        styleSeries(api, spec, theme);
        markers?.setMarkers(markersOf(spec, intraday, theme));
      }
    });
    retheme.observe(document.documentElement, { attributes: true });
    return () => {
      retheme.disconnect();
      refit.disconnect();
      cancelAnimationFrame(frame);
      chart.remove();
    };
  }, [series, intraday]);

  return <div ref={host} role="img" aria-label={label} className="w-full" style={{ height }} />;
}
