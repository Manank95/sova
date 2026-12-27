import * as RadixPopover from "@radix-ui/react-popover";
import { lazy, Suspense, useId, useState, type ReactNode } from "react";
import { cx } from "./cx";
import { Icon } from "./Icon";
import { Skeleton } from "./states";

const Calendar = lazy(() => import("./Calendar"));

interface DateFieldProps {
  label: string;
  /** "2026-12-25", or "" for no date. */
  value: string;
  onChange: (value: string) => void;
  help?: ReactNode;
  className?: string;
}

const shown = new Intl.DateTimeFormat(undefined, { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" });
const DAY = /^\d{4}-\d{2}-\d{2}$/;

/** A labelled day, picked from a calendar (loaded on the first open). */
export function DateField({ label, value, onChange, help, className }: DateFieldProps) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const set = DAY.test(value);
  return (
    <div className={cx("flex min-w-0 flex-col gap-1", className)}>
      <label id={`${id}-label`} htmlFor={id} className="text-data text-muted">
        {label}
      </label>
      <div className="relative">
        <RadixPopover.Root open={open} onOpenChange={setOpen}>
          <RadixPopover.Trigger
            id={id}
            aria-labelledby={`${id}-label ${id}`}
            aria-describedby={help ? `${id}-help` : undefined}
            className="inline-flex h-control w-full min-w-40 items-center gap-2 rounded-control border border-line bg-bg px-control-x text-left text-ui hover:border-muted data-[state=open]:border-text"
          >
            <Icon name="calendar" size={14} className="text-muted" />
            <span className={set ? "text-text" : "text-muted"}>{set ? shown.format(new Date(`${value}T00:00:00Z`)) : "Any day"}</span>
          </RadixPopover.Trigger>
          <RadixPopover.Portal>
            <RadixPopover.Content align="start" sideOffset={4} collisionPadding={8} className="z-50 origin-(--radix-popover-content-transform-origin) rounded-control border border-line bg-surface p-3 text-ui shadow-overlay outline-none data-[state=closed]:animate-pop-out data-[state=open]:animate-pop-in">
              <Suspense fallback={<Skeleton className="h-64 w-64" />}>
                <Calendar
                  value={set ? value : ""}
                  onChange={(day) => {
                    onChange(day);
                    setOpen(false);
                  }}
                />
              </Suspense>
            </RadixPopover.Content>
          </RadixPopover.Portal>
        </RadixPopover.Root>
        {set && (
          <button type="button" aria-label={`Clear ${label.toLowerCase()}`} onClick={() => onChange("")} className="absolute inset-y-0 right-1 my-auto inline-flex size-7 items-center justify-center text-muted hover:text-text">
            <Icon name="close" size={14} />
          </button>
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
