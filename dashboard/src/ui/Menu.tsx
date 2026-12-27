import * as RadixMenu from "@radix-ui/react-dropdown-menu";
import { useRef, type ReactElement, type ReactNode } from "react";
import { Icon } from "./Icon";
import { Glide } from "./motion";

const CONTENT =
  "z-50 min-w-52 origin-(--radix-dropdown-menu-content-transform-origin) rounded-control border border-line bg-surface p-1 text-ui shadow-overlay data-[state=closed]:animate-pop-out data-[state=open]:animate-pop-in";
const ITEM =
  "relative flex min-h-row cursor-pointer items-center gap-2.5 rounded-cell px-control-x outline-none select-none data-[disabled]:cursor-not-allowed data-[disabled]:opacity-50";

/** The rows of one list, and the highlight that slides between them. */
function Rows({ children }: { children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null);
  return (
    <div ref={box} className="relative">
      <Glide box={box} selector="[data-highlighted], [data-state=open]" watch="data-highlighted" className="rounded-cell bg-raised" />
      {children}
    </div>
  );
}


interface MenuProps {
  /** The button that opens the menu. */
  trigger: ReactElement;
  onOpenChange?: (open: boolean) => void;
  /** Where the menu opens; a trigger at the foot of the rail opens to its right. */
  side?: "bottom" | "top" | "right";
  align?: "start" | "end";
  children: ReactNode;
}

export function Menu({ trigger, onOpenChange, side = "bottom", align = "end", children }: MenuProps) {
  return (
    <RadixMenu.Root onOpenChange={onOpenChange}>
      <RadixMenu.Trigger asChild>{trigger}</RadixMenu.Trigger>
      <RadixMenu.Portal>
        <RadixMenu.Content side={side} align={align} sideOffset={6} collisionPadding={8} className={CONTENT}>
          <Rows>{children}</Rows>
        </RadixMenu.Content>
      </RadixMenu.Portal>
    </RadixMenu.Root>
  );
}

interface MenuItemProps {
  onSelect: () => void;
  disabled?: boolean;
  children: ReactNode;
}

export function MenuItem({ onSelect, disabled, children }: MenuItemProps) {
  return (
    <RadixMenu.Item className={ITEM} onSelect={onSelect} disabled={disabled}>
      {children}
    </RadixMenu.Item>
  );
}

/** A nested menu: the label opens a second list to the side. */
export function MenuSub({ label, children }: { label: string; children: ReactNode }) {
  return (
    <RadixMenu.Sub>
      <RadixMenu.SubTrigger className={ITEM}>
        <span className="flex-1">{label}</span>
        <Icon name="chevronRight" size={14} />
      </RadixMenu.SubTrigger>
      <RadixMenu.Portal>
        <RadixMenu.SubContent sideOffset={4} collisionPadding={8} className={CONTENT}>
          <Rows>{children}</Rows>
        </RadixMenu.SubContent>
      </RadixMenu.Portal>
    </RadixMenu.Sub>
  );
}

/** Non-interactive text inside a menu: who is signed in, why a list is empty. */
export function MenuNote({ children }: { children: ReactNode }) {
  return <RadixMenu.Label className="px-control-x py-1.5 text-data text-muted">{children}</RadixMenu.Label>;
}

export function MenuSeparator() {
  return <RadixMenu.Separator className="my-1 h-px bg-line" />;
}
