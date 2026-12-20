import { useId, type ReactNode } from "react";
import { cx } from "./cx";

const CONTROL = "h-control rounded-control border border-line bg-bg px-2 text-ui text-text";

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
  /** A note under the field: the allowed range, the unit. */
  help?: ReactNode;
  className?: string;
}

/** A labelled one-line field. The label is always visible; a placeholder is only a hint. */
export function TextField({ label, value, onChange, placeholder, type = "text", min, max, help, className }: TextFieldProps) {
  const id = useId();
  return (
    <div className={cx("flex min-w-0 flex-col gap-0.5", className)}>
      <label htmlFor={id} className="text-data text-muted">
        {label}
      </label>
      <input
        id={id}
        type={type}
        inputMode={type === "number" ? "decimal" : undefined}
        value={value}
        min={min}
        max={max}
        step={type === "number" ? "any" : undefined}
        placeholder={placeholder}
        onChange={(event) => onChange(event.target.value)}
        aria-describedby={help ? `${id}-help` : undefined}
        className={cx(CONTROL, "min-w-0", type === "number" && "font-data")}
      />
      {help && (
        <p id={`${id}-help`} className="m-0 text-data text-muted">
          {help}
        </p>
      )}
    </div>
  );
}

interface SelectFieldProps {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: readonly { value: string; label: string }[];
}

/** A labelled native select: the platform's own list, keyboard and phone picker. */
export function SelectField({ label, value, onChange, options }: SelectFieldProps) {
  const id = useId();
  return (
    <div className="flex min-w-0 flex-col gap-0.5">
      <label htmlFor={id} className="text-data text-muted">
        {label}
      </label>
      <select id={id} value={value} onChange={(event) => onChange(event.target.value)} className={CONTROL}>
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
    </div>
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
  return (
    // Never wider than its container: a long set scrolls inside itself, not the page.
    <div role="group" aria-label={label} className="inline-flex max-w-full shrink-0 overflow-x-auto rounded-control border border-line">
      {options.map((option) => {
        const on = option.value === value;
        return (
          <button
            key={option.value}
            type="button"
            aria-pressed={on}
            onClick={() => onChange(option.value)}
            className={cx(
              "h-control border-r border-line px-2 text-data whitespace-nowrap first:rounded-l-control last:rounded-r-control last:border-r-0",
              on ? "bg-raised font-semibold text-text" : "text-muted hover:text-text",
            )}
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

/** A labelled slider: the native range input, with its value written out beside the label. */
export function RangeField({ label, value, onChange, min, max, step, format }: RangeFieldProps) {
  const id = useId();
  return (
    <div className="flex min-w-0 flex-col gap-0.5">
      <label htmlFor={id} className="text-data text-muted">
        {label}: <span className="font-data text-text">{format(value)}</span>
      </label>
      <input id={id} type="range" min={min} max={max} step={step} value={value} onChange={(event) => onChange(Number(event.target.value))} aria-valuetext={format(value)} className="h-control w-full min-w-32 accent-(--sv-accent)" />
    </div>
  );
}
