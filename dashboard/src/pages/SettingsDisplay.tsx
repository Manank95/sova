import type { Money } from "../api/types";
import { THEME_AXES, type Choice, type Theme } from "../theme/sets";
import { useMe } from "../shell/MeContext";
import { useTheme } from "../theme/ThemeProvider";
import { Badge, Button, cx, DataTable, MoneyText, Panel, Pct, RangeBar, Sparkline, StatusDot, useToast, type Column } from "../ui";
import { Prose } from "../ui/Prose";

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
}

function Axis<K extends keyof Theme>({ axis, choices }: AxisProps<K>) {
  const { theme, setTheme } = useTheme();
  return (
    <fieldset className="m-0 min-w-0 border-0 p-0">
      <legend className="mb-1.5 p-0 text-ui font-semibold">{AXIS_LABEL[axis]}</legend>
      <div className="flex flex-wrap gap-1.5">
        {choices.map((choice) => {
          const chosen = theme[axis] === choice.value;
          return (
            <label
              key={choice.value}
              className={cx(
                "flex min-w-36 flex-1 cursor-pointer flex-col rounded-control border px-2.5 py-1.5 has-focus-visible:outline-2 has-focus-visible:outline-signal",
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

/** Settings, Display: choose the look; every choice applies at once and is kept on this device. */
export default function SettingsDisplay() {
  const me = useMe();
  const { resetTheme } = useTheme();
  const toast = useToast();
  return (
    <div className="flex flex-col gap-gap p-pad">
      <header className="flex flex-wrap items-end gap-3">
        <div className="min-w-0 flex-1">
          <h1 className="m-0 text-title font-semibold">Display</h1>
          <p className="m-0 max-w-measure text-ui text-muted">
            Changes apply as you choose them and are remembered in this browser. Gain, loss and the amber signal mean the same
            in every palette.
          </p>
        </div>
        <Button
          onClick={() => {
            resetTheme();
            toast("Display reset to the night desk defaults");
          }}
        >
          Reset display
        </Button>
      </header>
      <div className="grid gap-gap xl:grid-cols-[minmax(0,26rem)_minmax(0,1fr)] xl:items-start">
        <Panel title="Look">
          <div className="flex flex-col gap-4">
            <Axis axis="mode" choices={THEME_AXES.mode} />
            <Axis axis="palette" choices={THEME_AXES.palette} />
            <Axis axis="font" choices={THEME_AXES.font} />
            <Axis axis="radius" choices={THEME_AXES.radius} />
            <Axis axis="density" choices={THEME_AXES.density} />
            {me.sections.includes("news") && <Axis axis="ticker" choices={THEME_AXES.ticker} />}
          </div>
        </Panel>
        <Preview />
      </div>
    </div>
  );
}
