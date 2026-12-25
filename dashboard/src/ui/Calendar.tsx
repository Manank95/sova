import { DayPicker } from "react-day-picker";
import { Icon } from "./Icon";

const pad = (value: number) => String(value).padStart(2, "0");

interface CalendarProps {
  value: string;
  onChange: (value: string) => void;
}

const NAV = "inline-flex size-8 items-center justify-center rounded-control text-muted hover:bg-raised hover:text-text aria-disabled:opacity-40";

/** One month of days. The date is a calendar day: it is never shifted by a time zone. */
export default function Calendar({ value, onChange }: CalendarProps) {
  const [year, month, day] = value.split("-").map(Number);
  const selected = value ? new Date(year!, month! - 1, day) : undefined;
  return (
    <DayPicker
      mode="single"
      autoFocus
      showOutsideDays
      selected={selected}
      defaultMonth={selected}
      // Choosing the chosen day again keeps it; clearing has its own button.
      onSelect={(_, date) => onChange(`${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`)}
      classNames={{
        months: "relative",
        month_caption: "flex h-8 items-center px-1 font-semibold",
        nav: "absolute top-0 right-0 z-10 flex gap-1",
        button_previous: NAV,
        button_next: NAV,
        month_grid: "mt-2 border-collapse",
        weekday: "size-9 text-meta font-normal text-muted",
        day: "p-0 text-center",
        day_button: "inline-flex size-9 items-center justify-center rounded-control hover:bg-raised",
        selected: "[&>button]:bg-text [&>button]:font-semibold [&>button]:text-bg",
        today: "[&>button]:border [&>button]:border-muted",
        outside: "text-muted opacity-60",
      }}
      components={{ Chevron: ({ orientation }) => <Icon name={orientation === "left" ? "chevronLeft" : "chevronRight"} /> }}
    />
  );
}
