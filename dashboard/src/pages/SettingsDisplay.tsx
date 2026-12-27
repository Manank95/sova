import { useEffect, useState, type ReactNode } from "react";
import type { Money } from "../api/types";
import { THEME_AXES, type Choice, type Theme } from "../theme/sets";
import { useMe } from "../shell/MeContext";
import { displayLockReason } from "../shell/useDisplaySync";
import { useTheme } from "../theme/ThemeProvider";
import { Badge, Button, cx, DataTable, Icon, MoneyText, OptionCards, Panel, Pct, RangeBar, Sparkline, StatusDot, useToast, type Column } from "../ui";
import { TimeChart, type ChartSeries } from "../ui/lazy";
import { Prose } from "../ui/Prose";
import { SettingsFrame } from "./settings/SettingsFrame";

const LOCK_ID = "display-locked";

/** A corner of the desk in miniature, drawn with the choice it stands for: the root attributes
 * work on any element, so no colour or radius is repeated here. */
function MiniDesk({ mode, palette }: { mode: string; palette: string }) {
  return (
    <span data-mode={mode} data-palette={palette} aria-hidden="true" className="flex h-20 overflow-hidden border border-line bg-bg">
      <span className="flex w-1/5 flex-col gap-1.5 border-r border-line bg-surface p-1.5">
        <span className="h-1 bg-text" />
        <span className="h-1 bg-line" />
        <span className="h-1 bg-line" />
      </span>
      <span className="flex min-w-0 flex-1 flex-col gap-1.5 p-1.5">
        <span className="flex gap-1.5">
          <span className="h-4 flex-1 border border-line bg-surface" />
          <span className="h-4 flex-1 border border-line bg-surface" />
          <span className="h-4 w-2 bg-signal" />
        </span>
        <span className="flex flex-1 items-end gap-1 border border-line bg-surface p-1">
          {MINI_BARS.map((height, index) => (
            <span key={index} className="flex-1 bg-accent" style={{ height: `${height}%` }} />
          ))}
          <span className="h-full w-1.5 self-end bg-gain" />
          <span className="h-1/2 w-1.5 self-end bg-loss" />
        </span>
      </span>
    </span>
  );
}
const MINI_BARS = [35, 55, 45, 70, 60, 90];

const MiniCorner = ({ radius }: { radius: string }) => (
  <span data-radius={radius} aria-hidden="true" className="flex h-12 items-center justify-center gap-2">
    <span className="flex h-8 items-center rounded-control border border-muted px-control-x text-data">Button</span>
    <span className="flex h-5 items-center rounded-cell border border-muted px-tag text-meta leading-none">Tag</span>
  </span>
);

const MINI_ROWS: Record<string, { n: number; height: string }> = { comfortable: { n: 3, height: "h-3.5" }, compact: { n: 4, height: "h-2.5" }, tight: { n: 6, height: "h-1.75" } };
const MiniRows = ({ density }: { density: string }) => (
  <span aria-hidden="true" className="flex h-12 flex-col justify-center">
    {Array.from({ length: MINI_ROWS[density]?.n ?? 3 }, (_, row) => (
      <span key={row} className={cx("flex items-center gap-2 border-b border-line", MINI_ROWS[density]?.height)}>
        <span className="h-1 flex-1 bg-muted" />
        <span className="h-1 w-6 bg-muted" />
      </span>
    ))}
  </span>
);

const MiniType = ({ font }: { font: string }) => (
  <span data-font={font} aria-hidden="true" className="flex h-12 items-center justify-between gap-2 font-ui">
    <span className="text-title leading-none font-semibold">Ag</span>
    <span className="font-data text-data">1,234.56</span>
  </span>
);

interface AxisProps<K extends keyof Theme> {
  axis: K;
  legend: string;
  choices: readonly Choice<Theme[K]>[];
  locked: boolean;
  layout?: string;
  preview: (value: Theme[K]) => ReactNode;
}

function Axis<K extends keyof Theme>({ axis, legend, choices, locked, layout, preview }: AxisProps<K>) {
  const { theme, setTheme } = useTheme();
  return (
    <OptionCards
      legend={legend}
      name={axis}
      value={theme[axis] as string}
      onChange={(value) => setTheme({ [axis]: value } as Partial<Theme>)}
      options={choices.map((choice) => ({ value: choice.value as string, label: choice.label, note: choice.note, preview: preview(choice.value) }))}
      layout={layout}
      disabled={locked}
      describedBy={locked ? LOCK_ID : undefined}
    />
  );
}

// The preview needs something to draw. These rows are invented and labelled as a sample on
// screen; they are not read from the book and never leave this page.
interface SampleRow {
  name: string;
  value: Money;
  change: number;
  used: number;
}
const SAMPLE_ROWS: SampleRow[] = [
  { name: "Sample row A", value: { amount: "12480.50", currency: "USD" }, change: 0.84, used: 18 },
  { name: "Sample row B", value: { amount: "57914.00", currency: "INR" }, change: -1.27, used: 6 },
];
const SAMPLE_TREND = [4, 6, 5, 8, 7, 9, 12, 11, 14, 13, 17];
// Thirty invented sessions for the chart: a line against a dashed reference, as the
// performance charts draw a strategy against its benchmark.
const SAMPLE_DAYS = Array.from({ length: 30 }, (_, index) => `2026-01-${String(index + 1).padStart(2, "0")}T00:00:00Z`);
const SAMPLE_CHART: ChartSeries[] = [
  { id: "sample", kind: "line", tone: "accent", unit: "percent", points: SAMPLE_DAYS.map((t, index) => ({ t, value: Math.round((index * 0.11 + Math.sin(index / 2.4) * 0.9) * 100) / 100 })) },
  { id: "reference", kind: "line", tone: "text", dashed: true, unit: "percent", points: SAMPLE_DAYS.map((t, index) => ({ t, value: Math.round((index * 0.06 + Math.cos(index / 3.1) * 0.5 - 0.5) * 100) / 100 })) },
];
const SAMPLE_COLUMNS: Column<SampleRow>[] = [
  { id: "name", header: "Name", primary: true, cell: (row) => row.name, sortValue: (row) => row.name },
  { id: "value", header: "Value", primary: true, align: "right", cell: (row) => <MoneyText value={row.value} />, sortValue: (row) => Number(row.value.amount) },
  { id: "change", header: "Change", primary: true, align: "right", cell: (row) => <Pct value={row.change} signed />, sortValue: (row) => row.change },
  {
    id: "used",
    header: "In use",
    cell: (row) => (
      <span className="block w-24">
        <RangeBar value={row.used} target={20} min={0} max={40} scaleMax={50} label={`${row.used}% in use, target 20%`} />
      </span>
    ),
    sortValue: (row) => row.used,
  },
];

/** What a button does while its request runs, to try without changing anything. */
function TryButton() {
  const [state, setState] = useState<"idle" | "working" | "done">("idle");
  useEffect(() => {
    if (state === "idle") return;
    const timer = setTimeout(() => setState(state === "working" ? "done" : "idle"), state === "working" ? 1200 : 900);
    return () => clearTimeout(timer);
  }, [state]);
  return (
    <Button variant="primary" state={state} onClick={() => setState("working")}>
      Primary: press me
    </Button>
  );
}

function Preview() {
  return (
    <Panel title="Preview" meta="Sample content, not from your book">
      <div className="flex flex-col gap-gap">
        <DataTable label="Sample table" columns={SAMPLE_COLUMNS} rows={SAMPLE_ROWS} rowKey={(row) => row.name} />
        <div className="flex flex-wrap items-center gap-3">
          <TryButton />
          <Button>Secondary</Button>
          <Button variant="ghost">Quiet</Button>
          <Badge tone="signal">Needs attention</Badge>
          <Badge tone="gain">Filled</Badge>
          <Badge>Paper</Badge>
          <span className="inline-flex items-center gap-1.5 text-ui">
            <StatusDot tone="gain" shape="on" label="on" /> trading
          </span>
          <span className="inline-flex items-center gap-1.5 text-ui">
            <StatusDot tone="fault" shape="alert" label="alert" /> halted
          </span>
          <Sparkline values={SAMPLE_TREND} label="Sample rising trend line" />
        </div>
        {/* The same chart component the performance and instrument pages use: it reads the
            theme's variables, so it shows what a palette, mode or font does to a chart. */}
        <figure className="m-0 flex flex-col gap-1">
          <TimeChart label="Sample chart: an invented line against a dashed reference line, in percent, over thirty days" series={SAMPLE_CHART} height={180} />
          <figcaption className="text-data text-muted">Sample chart: a solid line against a dashed reference. The figures are invented.</figcaption>
        </figure>
        <Prose>
          <p>
            This is how a report reads. Figures such as 1,234.56 and ▲ +0.31% keep tabular widths, so a column of numbers lines up whichever font set is
            chosen.
          </p>
        </Prose>
      </div>
    </Panel>
  );
}

/**
 * Settings, Display: choose the look. Every choice applies at once, is kept in this browser
 * (so the next load paints it before anything is fetched) and is saved to the viewer's own
 * account, so it follows them to another browser (`shell/useDisplaySync`). While an admin
 * previews someone the choices are off: the server refuses the save, and a look chosen on
 * someone else's screen would not be the admin's own.
 */
export default function SettingsDisplay() {
  const me = useMe();
  const { theme, resetTheme } = useTheme();
  const toast = useToast();
  const locked = displayLockReason(me);
  return (
    <SettingsFrame
      page="display"
      lead="Choices apply at once and are saved to your account."
      action={
        <Button
          disabled={locked !== null}
          aria-describedby={locked ? LOCK_ID : undefined}
          onClick={() => {
            resetTheme();
            toast("Display reset to the defaults");
          }}
        >
          Reset display
        </Button>
      }
    >
      {locked && (
        <p id={LOCK_ID} role="note" className="m-0 flex max-w-3xl items-start gap-1.5 rounded-control border border-line bg-raised px-2 py-1 text-ui">
          <Icon name="eye" className="mt-0.5 shrink-0 text-info" />
          <span className="min-w-0">{locked}</span>
        </p>
      )}
      <div className="grid gap-gap @4xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] @4xl:items-start">
        <div className="flex flex-col gap-gap">
          <Panel title="Colour">
            <div className="flex flex-col gap-6">
              <Axis axis="mode" legend="Mode" choices={THEME_AXES.mode} locked={locked !== null} preview={(value) => <MiniDesk mode={value} palette={theme.palette} />} />
              <Axis axis="palette" legend="Palette" layout="grid-cols-[repeat(auto-fill,minmax(8.5rem,1fr))]" choices={THEME_AXES.palette} locked={locked !== null} preview={(value) => <MiniDesk mode={theme.mode} palette={value} />} />
            </div>
          </Panel>
          <Panel title="Shape and type">
            <div className="flex flex-col gap-6">
              <Axis axis="radius" legend="Corners" choices={THEME_AXES.radius} locked={locked !== null} preview={(value) => <MiniCorner radius={value} />} />
              <Axis axis="density" legend="Density" choices={THEME_AXES.density} locked={locked !== null} preview={(value) => <MiniRows density={value} />} />
              <Axis axis="font" legend="Fonts" choices={THEME_AXES.font} locked={locked !== null} preview={(value) => <MiniType font={value} />} />
            </div>
          </Panel>
        </div>
        <Preview />
      </div>
    </SettingsFrame>
  );
}
