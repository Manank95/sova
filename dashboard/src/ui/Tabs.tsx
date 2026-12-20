import * as RadixTabs from "@radix-ui/react-tabs";
import type { ReactNode } from "react";

interface TabsProps {
  value: string;
  onValueChange: (value: string) => void;
  /** Names the tab list for screen readers. */
  label: string;
  tabs: readonly { value: string; label: string }[];
  /** One `TabPanel` per tab. */
  children: ReactNode;
}

export function Tabs({ value, onValueChange, label, tabs, children }: TabsProps) {
  return (
    <RadixTabs.Root value={value} onValueChange={onValueChange}>
      <RadixTabs.List aria-label={label} className="flex gap-1 overflow-x-auto overflow-y-hidden shadow-[inset_0_-1px_0_var(--sv-line)]">
        {tabs.map((tab) => (
          <RadixTabs.Trigger
            key={tab.value}
            value={tab.value}
            className="h-control border-b-2 border-transparent px-3 text-ui whitespace-nowrap text-muted hover:text-text data-[state=active]:border-text data-[state=active]:font-semibold data-[state=active]:text-text"
          >
            {tab.label}
          </RadixTabs.Trigger>
        ))}
      </RadixTabs.List>
      {children}
    </RadixTabs.Root>
  );
}

export function TabPanel({ value, children }: { value: string; children: ReactNode }) {
  return (
    <RadixTabs.Content value={value} className="pt-pad">
      {children}
    </RadixTabs.Content>
  );
}
