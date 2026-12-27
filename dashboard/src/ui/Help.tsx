import * as RadixPopover from "@radix-ui/react-popover";
import type { ReactNode } from "react";
import { Icon } from "./Icon";

interface HelpProps {
  /** The thing explained, for the button's name: "Accuracy". */
  about: string;
  children: ReactNode;
}

/** A "?" beside a name that needs a sentence. A click or Enter opens it, so it works on touch
 * and stays open to be read; it never holds the only copy of a figure. */
export function Help({ about, children }: HelpProps) {
  return (
    <RadixPopover.Root>
      <RadixPopover.Trigger asChild>
        <button type="button" aria-label={`What is ${about}?`} onClick={(event) => event.stopPropagation()} className="ml-0.5 inline-flex size-5 items-center justify-center align-middle text-muted opacity-70 hover:text-text hover:opacity-100">
          <Icon name="help" size={14} />
        </button>
      </RadixPopover.Trigger>
      <RadixPopover.Portal>
        <RadixPopover.Content
          sideOffset={4}
          collisionPadding={8}
          onClick={(event) => event.stopPropagation()}
          className="z-50 max-w-80 origin-(--radix-popover-content-transform-origin) rounded-control border border-line bg-surface p-3 font-ui text-data font-normal whitespace-normal text-text shadow-overlay outline-none data-[state=closed]:animate-pop-out data-[state=open]:animate-pop-in"
        >
          {children}
        </RadixPopover.Content>
      </RadixPopover.Portal>
    </RadixPopover.Root>
  );
}
