import * as RadixPopover from "@radix-ui/react-popover";
import * as RadixSelect from "@radix-ui/react-select";
import { useId, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { cx } from "./cx";
import { Icon } from "./Icon";

export interface SelectOption {
  value: string;
  label: string;
}

interface SelectFieldProps {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: readonly SelectOption[];
  /** Keep the label for screen readers only, where the row already says what is chosen. */
  hideLabel?: boolean;
  disabled?: boolean;
  className?: string;
}

const TRIGGER =
  "inline-flex h-control w-full min-w-32 items-center justify-between gap-2 rounded-control border border-line bg-bg px-control-x text-left text-ui text-text hover:border-muted disabled:opacity-50 data-[state=open]:border-text";
const LIST = "z-50 overflow-hidden rounded-control border border-line bg-surface text-ui shadow-overlay data-[state=closed]:animate-pop-out data-[state=open]:animate-pop-in";
const ROW = "relative flex min-h-8 cursor-pointer items-center gap-2 rounded-cell py-1.5 pr-8 pl-control-x outline-none select-none";

/** Past this many options the list gets a box to type in. */
const SEARCH_FROM = 12;
/** The list primitive keeps "" for "nothing chosen", and our filters use "" for "any". */
const EMPTY = "\u0000any";

/** A labelled choice from a list. A long list can be searched. */
export function SelectField(props: SelectFieldProps) {
  const id = useId();
  const { label, hideLabel, className } = props;
  return (
    <div className={cx("flex min-w-0 flex-col gap-1", className)}>
      <label id={`${id}-label`} htmlFor={id} className={hideLabel ? "sr-only" : "text-data text-muted"}>
        {label}
      </label>
      {props.options.length > SEARCH_FROM ? <SearchSelect {...props} id={id} /> : <PlainSelect {...props} id={id} />}
    </div>
  );
}

function PlainSelect({ id, value, onChange, options, disabled }: SelectFieldProps & { id: string }) {
  return (
    <RadixSelect.Root value={value === "" ? EMPTY : value} onValueChange={(next) => onChange(next === EMPTY ? "" : next)} disabled={disabled}>
      <RadixSelect.Trigger id={id} aria-labelledby={`${id}-label ${id}`} className={TRIGGER}>
        <span className="min-w-0 truncate">
          <RadixSelect.Value />
        </span>
        <RadixSelect.Icon className="text-muted">
          <Icon name="chevronDown" size={14} />
        </RadixSelect.Icon>
      </RadixSelect.Trigger>
      <RadixSelect.Portal>
        <RadixSelect.Content position="popper" sideOffset={4} collisionPadding={8} className={cx(LIST, "max-h-(--radix-select-content-available-height) min-w-(--radix-select-trigger-width) origin-(--radix-select-content-transform-origin)")}>
          <RadixSelect.Viewport className="p-1">
            {options.map((option) => (
              <RadixSelect.Item key={option.value} value={option.value === "" ? EMPTY : option.value} className={cx(ROW, "data-[highlighted]:bg-raised data-[state=checked]:font-semibold")}>
                <RadixSelect.ItemText>{option.label}</RadixSelect.ItemText>
                <RadixSelect.ItemIndicator className="absolute right-2.5">
                  <Icon name="check" size={14} />
                </RadixSelect.ItemIndicator>
              </RadixSelect.Item>
            ))}
          </RadixSelect.Viewport>
        </RadixSelect.Content>
      </RadixSelect.Portal>
    </RadixSelect.Root>
  );
}

function SearchSelect({ id, label, value, onChange, options, disabled }: SelectFieldProps & { id: string }) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [at, setAt] = useState(0);
  const list = useRef<HTMLUListElement>(null);
  const found = useMemo(() => {
    const words = query.trim().toLowerCase();
    return words ? options.filter((option) => option.label.toLowerCase().includes(words)) : options;
  }, [options, query]);
  const active = Math.min(at, found.length - 1);

  const change = (next: boolean) => {
    setOpen(next);
    setQuery("");
    setAt(next ? Math.max(0, options.findIndex((option) => option.value === value)) : 0);
  };
  const choose = (option: SelectOption) => {
    onChange(option.value);
    change(false);
  };
  const move = (to: number) => {
    const next = Math.max(0, Math.min(found.length - 1, to));
    setAt(next);
    list.current?.children[next]?.scrollIntoView?.({ block: "nearest" });
  };
  const onKey = (event: KeyboardEvent) => {
    if (event.key === "ArrowDown") move(active + 1);
    else if (event.key === "ArrowUp") move(active - 1);
    else if (event.key === "Home") move(0);
    else if (event.key === "End") move(found.length - 1);
    else if (event.key === "Enter" && found[active]) choose(found[active]);
    else return;
    event.preventDefault();
  };

  return (
    <RadixPopover.Root open={open} onOpenChange={change}>
      <RadixPopover.Trigger id={id} disabled={disabled} aria-labelledby={`${id}-label ${id}`} aria-haspopup="listbox" className={TRIGGER}>
        <span className="min-w-0 truncate">{options.find((option) => option.value === value)?.label ?? value}</span>
        <Icon name="chevronDown" size={14} className="text-muted" />
      </RadixPopover.Trigger>
      <RadixPopover.Portal>
        <RadixPopover.Content align="start" sideOffset={4} collisionPadding={8} className={cx(LIST, "flex max-h-[min(22rem,var(--radix-popover-content-available-height))] w-(--radix-popover-trigger-width) min-w-60 origin-(--radix-popover-content-transform-origin) flex-col")}>
          <div className="flex items-center gap-2 border-b border-line px-control-x text-muted">
            <Icon name="search" size={14} />
            <input
              role="combobox"
              aria-label={`Search ${label.toLowerCase()}`}
              aria-expanded="true"
              aria-controls={`${id}-list`}
              aria-activedescendant={found[active] ? `${id}-${active}` : undefined}
              value={query}
              placeholder="Type to filter"
              onChange={(event) => {
                setQuery(event.target.value);
                setAt(0);
              }}
              onKeyDown={onKey}
              className="h-9 min-w-0 flex-1 border-0 bg-transparent p-0 text-ui text-text outline-none"
            />
          </div>
          <ul ref={list} id={`${id}-list`} role="listbox" aria-label={label} className="sv-scroll m-0 min-h-0 flex-1 list-none overflow-y-auto p-1">
            {found.map((option, index) => (
              <li
                key={option.value}
                id={`${id}-${index}`}
                role="option"
                aria-selected={option.value === value}
                onPointerMove={() => setAt(index)}
                onClick={() => choose(option)}
                className={cx(ROW, index === active && "bg-raised", option.value === value && "font-semibold")}
              >
                <span className="min-w-0 truncate" title={option.label}>
                  {option.label}
                </span>
                {option.value === value && <Icon name="check" size={14} className="absolute right-2.5" />}
              </li>
            ))}
          </ul>
          {found.length === 0 && <p className="m-0 px-control-x py-3 text-data text-muted">Nothing matches "{query}"</p>}
        </RadixPopover.Content>
      </RadixPopover.Portal>
    </RadixPopover.Root>
  );
}
