import * as RadixTabs from "@radix-ui/react-tabs";
import { useEffect, useRef, type ReactNode } from "react";
import { Count } from "./Badge";
import { Glide } from "./motion";

interface TabsProps {
  value: string;
  onValueChange: (value: string) => void;
  /** Names the tab list for screen readers. */
  label: string;
  tabs: readonly { value: string; label: string; count?: number }[];
  /** One `TabPanel` per tab. */
  children: ReactNode;
}

export function Tabs({ value, onValueChange, label, tabs, children }: TabsProps) {
  const list = useRef<HTMLDivElement>(null);
  // On a narrow screen the list scrolls sideways: the open tab is brought into it.
  useEffect(() => {
    const box = list.current;
    const tab = box?.querySelector<HTMLElement>('[data-state="active"]');
    if (box && tab && box.scrollWidth > box.clientWidth) box.scrollLeft = tab.offsetLeft - box.offsetLeft - (box.clientWidth - tab.offsetWidth) / 2;
  }, [value]);
  return (
    <RadixTabs.Root value={value} onValueChange={onValueChange}>
      <RadixTabs.List ref={list} aria-label={label} className="relative flex gap-1 overflow-x-auto overflow-y-hidden shadow-[inset_0_-1px_0_var(--sv-line)]">
        <Glide box={list} selector='[data-state="active"]' on={value} className="border-b-2 border-text" />
        {tabs.map((tab) => (
          <RadixTabs.Trigger
            key={tab.value}
            value={tab.value}
            className="relative inline-flex h-10 items-center gap-2 px-3 text-ui whitespace-nowrap text-muted hover:text-text data-[state=active]:text-text focus-visible:-outline-offset-2"
          >
            {tab.label}
            {tab.count !== undefined && tab.count > 0 && <Count value={tab.count} />}
          </RadixTabs.Trigger>
        ))}
      </RadixTabs.List>
      {children}
    </RadixTabs.Root>
  );
}

export function TabPanel({ value, children }: { value: string; children: ReactNode }) {
  return (
    <RadixTabs.Content value={value} className="pt-gap outline-none">
      {children}
    </RadixTabs.Content>
  );
}
