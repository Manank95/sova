import type { Money } from "../api/types";
import { THEME_AXES, type Choice, type Theme } from "../theme/sets";
import { useMe } from "../shell/MeContext";
import { displayLockReason } from "../shell/useDisplaySync";
import { useTheme } from "../theme/ThemeProvider";
import { Badge, Button, cx, DataTable, Icon, MoneyText, Panel, Pct, RangeBar, Sparkline, StatusDot, useToast, type Column } from "../ui";
import { TimeChart, type ChartSeries } from "../ui/lazy";
import { Prose } from "../ui/Prose";
import { SettingsFrame } from "./settings/SettingsFrame";

const LOCK_ID = "display-locked";

const AXIS_LABEL: Record<keyof Theme, string> = {
  mode: "Mode",
  palette: "Palette",
  font: "Fonts",
  radius: "Corners",
  density: "Density",
  ticker: "News ticker",
};

interface AxisProps<K extends keyof Theme> {
  axis: K;
  choices: readonly Choice<Theme[K]>[];
  /** The choices cannot be changed right now; the page says why above them. */
  locked: boolean;
}

function Axis<K extends keyof Theme>({ axis, choices, locked }: AxisProps<K>) {
  const { theme, setTheme } = useTheme();
  return (
    <fieldset disabled={locked} aria-describedby={locked ? LOCK_ID : undefined} className="m-0 min-w-0 border-0 p-0 disabled:opacity-60">
      <legend className="mb-1.5 p-0 text-ui font-semibold">{AXIS_LABEL[axis]}</legend>
      <div className="flex flex-wrap gap-1.5">
        {choices.map((choice) => {
          const chosen = theme[axis] === choice.value;
          return (
            <label
              key={choice.value}
              className={cx(
                "flex min-w-36 flex-1 flex-col rounded-control border px-2.5 py-1.5 has-focus-visible:outline-2 has-focus-visible:outline-signal",
                !locked && "cursor-pointer",
                chosen ? "border-text bg-raised" : "border-line hover:border-muted",
              )}
            >
              <span className="flex items-center gap-1.5 text-ui font-semibold">
                <input
                  type="radio"
                  name={axis}
                  value={choice.value}
                  checked={chosen}
                  onChange={() => setTheme({ [axis]: choice.value } as Partial<Theme>)}
                  className="accent-(--sv-accent) outline-none"
                />
                {choice.label}
              </span>
              <span className="text-data text-muted">{choice.note}</span>
            </label>
          );
        })}
      </div>
    </fieldset>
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

function Preview() {
  return (
    <Panel title="Preview" meta="sample content, not from your book">
      <div className="flex flex-col gap-gap">
        <DataTable label="Sample table" columns={SAMPLE_COLUMNS} rows={SAMPLE_ROWS} rowKey={(row) => row.name} />
        <div className="flex flex-wrap items-center gap-3">
          <Button variant="primary">Primary action</Button>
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
            Reports are set in a reading serif at seventeen pixels with generous leading, because the long reports run to
            several thousand words and are read, not scanned.
          </p>
          <p>
            Figures such as 1,234.56 and ▲ +0.31% keep tabular widths, so a column of numbers lines up whichever font set is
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
  const { resetTheme } = useTheme();
  const toast = useToast();
  const locked = displayLockReason(me);
  return (
    <SettingsFrame
      page="display"
      lead="Changes apply as you choose them, are saved to your account and are remembered in this browser. Gain, loss and the amber signal mean the same in every palette."
      action={
        <Button
          disabled={locked !== null}
          aria-describedby={locked ? LOCK_ID : undefined}
          onClick={() => {
            resetTheme();
            toast("Display reset to the night desk defaults");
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
      <div className="grid gap-gap xl:grid-cols-[minmax(0,26rem)_minmax(0,1fr)] xl:items-start">
        <Panel title="Look">
          <div className="flex flex-col gap-4">
            <Axis axis="mode" choices={THEME_AXES.mode} locked={locked !== null} />
            <Axis axis="palette" choices={THEME_AXES.palette} locked={locked !== null} />
            <Axis axis="font" choices={THEME_AXES.font} locked={locked !== null} />
            <Axis axis="radius" choices={THEME_AXES.radius} locked={locked !== null} />
            <Axis axis="density" choices={THEME_AXES.density} locked={locked !== null} />
            {me.sections.includes("news") && <Axis axis="ticker" choices={THEME_AXES.ticker} locked={locked !== null} />}
          </div>
        </Panel>
        <Preview />
      </div>
    </SettingsFrame>
  );
}
