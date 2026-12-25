import * as RadixCheckbox from "@radix-ui/react-checkbox";
import { useId, type ReactNode } from "react";
import { cx } from "./cx";
import { Icon } from "./Icon";

interface CheckboxProps {
  checked: boolean;
  onChange: (checked: boolean) => void;
  disabled?: boolean;
  className?: string;
  children: ReactNode;
}

export function Checkbox({ checked, onChange, disabled, className, children }: CheckboxProps) {
  const id = useId();
  return (
    <div className={cx("flex min-h-8 items-start gap-2 text-ui", disabled && "opacity-50", className)}>
      <RadixCheckbox.Root
        id={id}
        checked={checked}
        disabled={disabled}
        onCheckedChange={(next) => onChange(next === true)}
        className="mt-0.5 inline-flex size-[1.125rem] shrink-0 items-center justify-center rounded-cell border border-muted bg-bg text-bg hover:border-text data-[state=checked]:border-text data-[state=checked]:bg-text"
      >
        <RadixCheckbox.Indicator>
          <Icon name="check" size={14} />
        </RadixCheckbox.Indicator>
      </RadixCheckbox.Root>
      <label htmlFor={id} className="min-w-0 cursor-pointer">
        {children}
      </label>
    </div>
  );
}
