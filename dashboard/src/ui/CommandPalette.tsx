import { Command, CommandGroup, CommandGroupLabel, CommandInput, CommandItem, CommandItemIcon, CommandList } from "@ui-sdk/react/command";
import type { ReactNode } from "react";
import { IconButton } from "./Button";
import { Dialog, DialogClose } from "./Dialog";
import { Icon, type IconName } from "./Icon";
import { InjectionFlag } from "./InjectionFlag";

export interface PaletteItem {
  /** Unique; handed back to `onAction` when the item runs. */
  value: string;
  label: string;
  /** A quieter second line: what kind of thing this is, its status. Plain text. */
  sublabel?: string;
  /** Extra words the caller's own filter may match: "theme dark light". */
  keywords?: string[];
  icon?: IconName;
  /** Shown but not runnable; `note` says why ("opens in M2"). */
  disabled?: boolean;
  note?: string;
  /** The label is an event headline that triage flagged as a possible injected instruction. */
  flagged?: boolean;
}

export interface PaletteGroup {
  label: string;
  items: PaletteItem[];
}

interface CommandPaletteProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** The text in the box; the caller filters and searches with it. */
  query: string;
  onQueryChange: (query: string) => void;
  /** Already filtered: every item given is shown. */
  groups: readonly PaletteGroup[];
  onAction: (value: string) => void;
  /** One line under the list: "Searching", why nothing matched, what a prefix does. */
  status?: ReactNode;
}

/**
 * The search box shell: arrows to move, Enter to run. The caller owns the text and decides
 * what matches (local pages and actions, server search results), so this list never filters.
 * The list behaviour (highlight, announcements) is UI SDK's `Command` (0.1.0-beta, spiked in
 * M0); the modal around it is the kit's Radix dialog. Loaded on first open, so it is its own
 * chunk.
 */
export default function CommandPalette({ open, onOpenChange, query, onQueryChange, groups, onAction, status }: CommandPaletteProps) {
  const shown = groups.filter((group) => group.items.length > 0);
  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="Search and commands" hideTitle top initialFocus={(content) => content.querySelector<HTMLElement>("input")}>
      <Command
        filter={false}
        query={query}
        onQueryChange={onQueryChange}
        onAction={(value) => {
          onOpenChange(false);
          onAction(String(value));
        }}
      >
        <div className="flex items-center gap-3 border-b border-line px-4">
          <Icon name="search" className="shrink-0 text-muted" />
          <CommandInput
            aria-label="Search Sova"
            placeholder="Search instruments, strategies, calls, events, pages"
            className="h-13 min-w-0 flex-1 bg-transparent text-body text-text outline-none placeholder:text-muted"
          />
          <kbd className="max-sm:hidden">Esc</kbd>
          {/* A phone has no Esc key, and the sheet leaves no page beside it to press. */}
          <DialogClose asChild>
            <IconButton icon="close" label="Close search" className="-mr-2 sm:hidden" />
          </DialogClose>
        </div>
        <CommandList className="max-h-[calc(100dvh-8rem)] overflow-y-auto p-2 sm:max-h-[60dvh]">
          {shown.map((group) => (
            <CommandGroup key={group.label}>
              <CommandGroupLabel className="px-3 pt-3 pb-1 text-meta text-muted">{group.label}</CommandGroupLabel>
              {group.items.map((item) => (
                <CommandItem
                  key={item.value}
                  value={item.value}
                  label={item.label}
                  disabled={item.disabled}
                  className="flex min-h-row cursor-pointer items-center gap-3 rounded-cell px-3 py-1.5 text-ui data-disabled:cursor-not-allowed data-disabled:text-muted data-highlighted:bg-raised"
                >
                  {item.icon && (
                    <CommandItemIcon className="inline-flex text-muted">
                      <Icon name={item.icon} />
                    </CommandItemIcon>
                  )}
                  <span className="min-w-0 flex-1">
                    {/* A hit's label can be a headline or a model-written title: isolated. */}
                    <bdi className="block truncate">{item.label}</bdi>
                    {item.sublabel && <bdi className="block truncate text-data text-muted">{item.sublabel}</bdi>}
                  </span>
                  {item.flagged && <InjectionFlag />}
                  {item.note && <span className="shrink-0 text-data text-muted">{item.note}</span>}
                </CommandItem>
              ))}
            </CommandGroup>
          ))}
        </CommandList>
        {status && (
          <p role="status" className="m-0 border-t border-line px-4 py-2 text-data text-muted">
            {status}
          </p>
        )}
      </Command>
    </Dialog>
  );
}
