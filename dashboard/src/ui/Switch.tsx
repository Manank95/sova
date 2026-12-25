import * as RadixSwitch from "@radix-ui/react-switch";
import { useId } from "react";

interface SwitchProps {
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
  label: string;
  disabled?: boolean;
}

/** On/off. The thumb's position and the "on"/"off" word carry the state, not colour alone. */
export function Switch({ checked, onCheckedChange, label, disabled }: SwitchProps) {
  const id = useId();
  return (
    <span className="inline-flex items-center gap-2">
      <RadixSwitch.Root
        id={id}
        checked={checked}
        onCheckedChange={onCheckedChange}
        disabled={disabled}
        className="relative h-5 w-9 shrink-0 rounded-pill border border-line bg-raised disabled:opacity-50 data-[state=checked]:border-accent data-[state=checked]:bg-accent"
      >
        <RadixSwitch.Thumb className="block size-3.5 translate-x-0.5 rounded-pill bg-text transition-transform duration-150 ease-out data-[state=checked]:translate-x-[1.125rem] data-[state=checked]:bg-accent-ink" />
      </RadixSwitch.Root>
      <label htmlFor={id} className="text-ui">
        {label}
        <span className="ml-1.5 text-data text-muted">{checked ? "on" : "off"}</span>
      </label>
    </span>
  );
}
