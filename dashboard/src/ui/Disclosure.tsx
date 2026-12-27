import * as RadixCollapsible from "@radix-ui/react-collapsible";
import type { ReactNode } from "react";
import { cx } from "./cx";
import { Icon } from "./Icon";

interface DisclosureProps {
  /** The line that opens and closes it. */
  summary: ReactNode;
  defaultOpen?: boolean;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  /** A bordered box of its own, for one that stands between panels. */
  boxed?: boolean;
  className?: string;
  children: ReactNode;
}

/** Detail behind a line of text. The content is not in the page until it is opened. */
export function Disclosure({ summary, defaultOpen, open, onOpenChange, boxed = false, className, children }: DisclosureProps) {
  return (
    <RadixCollapsible.Root defaultOpen={defaultOpen} open={open} onOpenChange={onOpenChange} className={cx(boxed && "rounded-panel border border-line bg-surface", className)}>
      <RadixCollapsible.Trigger className={cx("group flex w-full items-center gap-1.5 text-left text-data text-muted hover:text-text", boxed ? "min-h-row px-pad py-item" : "min-h-7")}>
        <Icon name="chevronRight" size={14} className="transition-transform duration-150 ease-out group-data-[state=open]:rotate-90" />
        <span className="min-w-0 flex-1">{summary}</span>
      </RadixCollapsible.Trigger>
      <RadixCollapsible.Content className="overflow-hidden data-[state=closed]:animate-close data-[state=open]:animate-open">
        <div className={boxed ? "border-t border-line p-pad" : "pt-1.5 pl-5"}>{children}</div>
      </RadixCollapsible.Content>
    </RadixCollapsible.Root>
  );
}
