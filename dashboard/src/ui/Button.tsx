import type { ButtonHTMLAttributes, ReactNode } from "react";
import { cx } from "./cx";
import { Icon, type IconName } from "./Icon";

type Variant = "primary" | "secondary" | "ghost" | "danger";

const VARIANTS: Record<Variant, string> = {
  primary: "bg-text text-bg hover:opacity-85",
  secondary: "border border-line bg-surface text-text hover:border-muted hover:bg-raised",
  ghost: "text-muted hover:bg-raised hover:text-text active:not-disabled:scale-[0.96] aria-pressed:bg-raised aria-pressed:text-text",
  danger: "border border-fault bg-surface text-text hover:bg-raised",
};

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
  icon?: IconName;
  children: ReactNode;
}

export function Button({ variant = "secondary", icon, className, children, type = "button", ...rest }: ButtonProps) {
  return (
    <button
      type={type}
      className={cx(
        "inline-flex h-control shrink-0 items-center justify-center gap-2 rounded-control px-control-x text-ui font-semibold whitespace-nowrap active:not-disabled:scale-[0.98]",
        "disabled:opacity-50",
        VARIANTS[variant],
        className,
      )}
      {...rest}
    >
      {icon && <Icon name={icon} />}
      {children}
    </button>
  );
}

interface IconButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  icon: IconName;
  /** The accessible name; icon buttons have no visible text. */
  label: string;
}

export function IconButton({ icon, label, className, type = "button", ...rest }: IconButtonProps) {
  return (
    <button
      type={type}
      aria-label={label}
      title={label}
      className={cx(
        "inline-flex size-control shrink-0 items-center justify-center rounded-control text-muted hover:bg-raised hover:text-text active:not-disabled:scale-[0.96] aria-pressed:bg-raised aria-pressed:text-text",
        className,
      )}
      {...rest}
    >
      <Icon name={icon} size={18} />
    </button>
  );
}
