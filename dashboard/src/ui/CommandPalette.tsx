import { Command, CommandEmpty, CommandGroup, CommandGroupLabel, CommandInput, CommandItem, CommandItemIcon, CommandList } from "@ui-sdk/react/command";
import { Dialog } from "./Dialog";
import { Icon, type IconName } from "./Icon";

export interface PaletteItem {
  /** Unique; handed back to `onAction` when the item runs. */
  value: string;
  label: string;
  /** Extra words the search matches: "theme dark light". */
  keywords?: string[];
  icon?: IconName;
}

export interface PaletteGroup {
  label: string;
  items: PaletteItem[];
}

interface CommandPaletteProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  groups: readonly PaletteGroup[];
  onAction: (value: string) => void;
}

/**
 * The search box shell: type to filter, arrows to move, Enter to run. The list behaviour
 * (filtering, highlight, announcements) is UI SDK's `Command` (0.1.0-beta, spiked in M0); the
 * modal around it is the kit's Radix dialog. Loaded on first open, so it is its own chunk.
 */
export default function CommandPalette({ open, onOpenChange, groups, onAction }: CommandPaletteProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="Search and commands" hideTitle top>
      <Command
        onAction={(value) => {
          onOpenChange(false);
          onAction(String(value));
        }}
      >
        <div className="flex items-center gap-2 border-b border-line px-pad">
          <Icon name="search" className="shrink-0 text-muted" />
          <CommandInput
            autoFocus
            aria-label="Search pages and actions"
            placeholder="Jump to a page or action"
            className="h-10 min-w-0 flex-1 bg-transparent text-body text-text outline-none placeholder:text-muted"
          />
          <kbd>Esc</kbd>
        </div>
        <CommandEmpty className="p-pad text-ui text-muted">
          No page or action matches. Search across instruments, calls, themes and reports arrives in M1.
        </CommandEmpty>
        <CommandList className="max-h-[50dvh] overflow-y-auto p-1">
          {groups.map((group) => (
            <CommandGroup key={group.label}>
              <CommandGroupLabel className="px-2 pt-2 pb-1 text-data text-muted">{group.label}</CommandGroupLabel>
              {group.items.map((item) => (
                <CommandItem
                  key={item.value}
                  value={item.value}
                  label={item.label}
                  keywords={item.keywords}
                  className="flex min-h-row cursor-pointer items-center gap-2 rounded-cell px-2 text-ui data-highlighted:bg-raised"
                >
                  {item.icon && (
                    <CommandItemIcon className="inline-flex text-muted">
                      <Icon name={item.icon} />
                    </CommandItemIcon>
                  )}
                  {item.label}
                </CommandItem>
              ))}
            </CommandGroup>
          ))}
        </CommandList>
      </Command>
    </Dialog>
  );
}
