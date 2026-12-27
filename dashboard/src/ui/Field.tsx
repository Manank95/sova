import * as RadixSlider from "@radix-ui/react-slider";
import { useId, useRef, type KeyboardEvent, type ReactNode } from "react";
import { cx } from "./cx";
import { DateField } from "./DateField";
import { Icon, type IconName } from "./Icon";
import { Glide } from "./motion";

export { SelectField, type SelectOption } from "./Select";

export const CONTROL = "h-control w-full rounded-control border border-line bg-bg px-control-x text-ui text-text placeholder:text-muted hover:border-muted focus:border-text";

interface TextFieldProps {
  label: string;
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  type?: "text" | "search" | "number" | "date";
  /** For numbers: the allowed range, shown to the browser's own validation. Any decimal is
   * accepted (`step="any"`); the server keeps three places. */
  min?: number;
  max?: number;
  /** For numbers: how far one press of + or − goes. */
  step?: number;
  /** A note under the field: the allowed range, the unit. */
  help?: ReactNode;
  className?: string;
}

const round = (value: number) => Math.round(value * 1000) / 1000;

/** A labelled one-line field. The label is always visible; a placeholder is only a hint. */
export function TextField(props: TextFieldProps) {
  const id = useId();
  const { label, value, onChange, placeholder, type = "text", min, max, step = 1, help, className } = props;
  if (type === "date") return <DateField label={label} value={value} onChange={onChange} help={help} className={className} />;
  const number = type === "number";
  const nudge = (by: number) => {
    const from = value.trim() === "" || !Number.isFinite(Number(value)) ? (min ?? 0) : Number(value) + by;
    onChange(String(round(Math.min(max ?? Infinity, Math.max(min ?? -Infinity, from)))));
  };
  return (
    <div className={cx("flex min-w-0 flex-col gap-1", className)}>
      <label htmlFor={id} className="text-data text-muted">
        {label}
      </label>
      <div className="relative">
        {type === "search" && <Icon name="search" size={14} className="pointer-events-none absolute inset-y-0 left-2.5 my-auto text-muted" />}
        <input
          id={id}
          type={type}
          inputMode={number ? "decimal" : undefined}
          value={value}
          min={min}
          max={max}
          step={number ? "any" : undefined}
          placeholder={placeholder}
          onChange={(event) => onChange(event.target.value)}
          aria-describedby={help ? `${id}-help` : undefined}
          className={cx(CONTROL, "min-w-0", number && "pr-17 font-data", type === "search" && "pl-8")}
        />
        {number && (
          <span className="absolute inset-y-px right-px flex border-l border-line">
            <Stepper icon="minus" label={`Decrease ${label}`} onClick={() => nudge(-step)} />
            <Stepper icon="plus" label={`Increase ${label}`} onClick={() => nudge(step)} />
          </span>
        )}
      </div>
      {help && (
        <p id={`${id}-help`} className="m-0 text-data text-muted">
          {help}
        </p>
      )}
    </div>
  );
}

/** Out of the tab order: the arrow keys in the field do the same. */
function Stepper({ icon, label, onClick }: { icon: IconName; label: string; onClick: () => void }) {
  return (
    <button type="button" tabIndex={-1} aria-label={label} onClick={onClick} className="inline-flex w-8 items-center justify-center text-muted hover:bg-raised hover:text-text">
      <Icon name={icon} size={14} />
    </button>
  );
}

interface SegmentedProps<T extends string> {
  /** Names the group for screen readers: "Range". */
  label: string;
  value: T;
  onChange: (value: T) => void;
  options: readonly { value: T; label: string }[];
}

/** A short set of exclusive choices shown side by side: a chart range, a grouping. */
export function Segmented<T extends string>({ label, value, onChange, options }: SegmentedProps<T>) {
  const box = useRef<HTMLDivElement>(null);
  const onKey = (event: KeyboardEvent<HTMLDivElement>) => {
    const step = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
    if (step === 0) return;
    const buttons = [...event.currentTarget.querySelectorAll("button")];
    const next = buttons[buttons.indexOf(document.activeElement as HTMLButtonElement) + step];
    if (next) {
      event.preventDefault();
      next.focus();
    }
  };
  return (
    // Never wider than its container: a long set scrolls inside itself, not the page.
    <div ref={box} role="group" aria-label={label} onKeyDown={onKey} className="relative inline-flex h-control max-w-full shrink-0 items-stretch gap-0.5 overflow-x-auto overflow-y-hidden rounded-control border border-line bg-bg p-[3px]">
      <Glide box={box} selector='[aria-pressed="true"]' on={value} className="rounded-cell bg-raised shadow-[inset_0_0_0_1px_var(--sv-line)]" />
      {options.map((option) => {
        const on = option.value === value;
        return (
          <button
            key={option.value}
            type="button"
            aria-pressed={on}
            onClick={() => onChange(option.value)}
            className={cx("relative inline-flex items-center justify-center rounded-cell px-3 text-data whitespace-nowrap max-sm:px-2", on ? "text-text" : "text-muted hover:text-text")}
          >
            {option.label}
          </button>
        );
      })}
    </div>
  );
}

interface RangeFieldProps {
  label: string;
  value: number;
  onChange: (value: number) => void;
  min: number;
  max: number;
  step: number;
  /** The value as the label shows it: "0.60 and up". */
  format: (value: number) => string;
}

/** A labelled slider with its value written out beside the label. */
export function RangeField({ label, value, onChange, min, max, step, format }: RangeFieldProps) {
  return (
    <div className="flex min-w-0 flex-col gap-1">
      <span className="text-data text-muted">
        {label}: <span className="font-data text-text">{format(value)}</span>
      </span>
      <RadixSlider.Root min={min} max={max} step={step} value={[value]} onValueChange={([next]) => next !== undefined && onChange(next)} className="relative flex h-control w-full min-w-36 cursor-pointer touch-none items-center select-none">
        <RadixSlider.Track className="relative h-1 grow bg-line">
          <RadixSlider.Range className="absolute h-full bg-text" />
        </RadixSlider.Track>
        <RadixSlider.Thumb aria-label={label} aria-valuetext={format(value)} className="block h-4 w-2.5 rounded-cell border border-text bg-text transition-transform hover:scale-y-110" />
      </RadixSlider.Root>
    </div>
  );
}
