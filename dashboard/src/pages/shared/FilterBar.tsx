import { useId, useState, type ReactNode } from "react";
import { Button, Count } from "../../ui";

interface FilterBarProps {
  /** The two or three filters used most, in one line. */
  children: ReactNode;
  /** The rest, opened by the "Filters" button. */
  more?: ReactNode;
  /** How many of the ones behind the button are set. */
  moreActive?: number;
  /** Any filter is set: offers "Clear filters". */
  active: boolean;
  onClear: () => void;
}

/** One calm line of filters. What is set but not in view is counted on the button. */
export function FilterBar({ children, more, moreActive = 0, active, onClear }: FilterBarProps) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <div className="border-b border-line">
      <div className="flex flex-wrap items-center gap-2 px-pad py-item">
        {children}
        {more && (
          <Button icon="sliders" aria-expanded={open} aria-controls={open ? id : undefined} aria-label={moreActive > 0 ? `Filters, ${moreActive} set` : "Filters"} onClick={() => setOpen((current) => !current)} className={open ? "border-text" : undefined}>
            Filters
            {moreActive > 0 && <Count value={moreActive} />}
          </Button>
        )}
        {active && (
          <Button variant="ghost" onClick={onClear}>
            Clear filters
          </Button>
        )}
      </div>
      {more && open && (
        <div id={id} className="grid animate-fade-in grid-cols-[repeat(auto-fill,minmax(min(100%,13rem),1fr))] items-end gap-x-4 gap-y-3 border-t border-line bg-bg p-pad">
          {more}
        </div>
      )}
    </div>
  );
}
