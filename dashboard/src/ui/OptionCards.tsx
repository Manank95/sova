import type { ReactNode } from "react";
import { cx } from "./cx";
import { Icon } from "./Icon";

interface OptionCardsProps<T extends string> {
  legend: ReactNode;
  /** The radio group's name in the form. */
  name: string;
  value: T | null;
  onChange: (value: T) => void;
  options: readonly { value: T; label: ReactNode; note?: ReactNode; /** A picture of the choice, above its name. */ preview?: ReactNode; disabled?: boolean }[];
  disabled?: boolean;
  describedBy?: string;
  /** Grid classes for the cards; by default they share the row. */
  layout?: string;
}

/** One choice of a few, each on its own card: the whole card is the target. The radio input is
 * there for the keyboard and for screen readers; what is drawn is ours. */
export function OptionCards<T extends string>({ legend, name, value, onChange, options, disabled, describedBy, layout = "grid-cols-[repeat(auto-fit,minmax(9rem,1fr))]" }: OptionCardsProps<T>) {
  return (
    <fieldset disabled={disabled} aria-describedby={describedBy} className="m-0 min-w-0 border-0 p-0 disabled:opacity-60">
      <legend className="mb-2 p-0 text-ui font-semibold">{legend}</legend>
      <div className={cx("grid gap-2", layout)}>
        {options.map((option) => {
          const chosen = option.value === value;
          const off = disabled || option.disabled;
          return (
            <label
              key={option.value}
              className={cx(
                "relative flex flex-col gap-1.5 rounded-control border p-3 transition-colors has-focus-visible:outline-2 has-focus-visible:outline-offset-1 has-focus-visible:outline-signal",
                off ? "cursor-not-allowed" : "cursor-pointer",
                option.disabled && "opacity-50",
                chosen ? "border-text bg-raised" : "border-line hover:border-muted",
              )}
            >
              <input type="radio" name={name} value={option.value} checked={chosen} disabled={option.disabled} onChange={() => onChange(option.value)} className="sr-only" />
              {option.preview}
              <span className="flex items-center justify-between gap-2 text-ui font-semibold">
                {option.label}
                {chosen && <Icon name="check" size={14} />}
              </span>
              {option.note && <span className="text-data text-muted">{option.note}</span>}
            </label>
          );
        })}
      </div>
    </fieldset>
  );
}
