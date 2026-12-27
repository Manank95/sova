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
  /** What a press set off: `working` until the request answers, `done` for the moment before
   * the button goes or can be pressed again. The button keeps its size and the focus, and
   * ignores presses meanwhile. */
  state?: "idle" | "working" | "done";
  children: ReactNode;
}

/** A turning ring, or a tick that draws itself. */
function Progress({ done }: { done: boolean }) {
  return (
    <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="2" className={done ? undefined : "animate-spin"}>
      {done ? <path d="m3 8.5 3.5 3.5L13 4.5" pathLength="1" strokeDasharray="1" className="animate-draw" /> : <path d="M8 2a6 6 0 1 1-6 6" />}
    </svg>
  );
}

export function Button({ variant = "secondary", icon, state = "idle", className, children, type = "button", onClick, ...rest }: ButtonProps) {
  const waits = state !== "idle";
  return (
    <button
      type={type}
      aria-busy={state === "working" || undefined}
      aria-disabled={waits || undefined}
      onClick={waits ? (event) => event.preventDefault() : onClick}
      className={cx(
        "relative inline-flex h-control shrink-0 items-center justify-center gap-2 rounded-control px-control-x text-ui font-semibold whitespace-nowrap active:not-disabled:scale-[0.98]",
        "disabled:opacity-50",
        VARIANTS[variant],
        className,
      )}
      {...rest}
    >
      {waits ? (
        <>
          <span aria-hidden="true" className="invisible inline-flex items-center gap-2">
            {icon && <Icon name={icon} />}
            {children}
          </span>
          <span className="absolute inset-0 inline-flex items-center justify-center">
            <Progress done={state === "done"} />
            <span className="sr-only">{state === "done" ? "Done" : "Working"}</span>
          </span>
        </>
      ) : (
        <>
          {icon && <Icon name={icon} />}
          {children}
        </>
      )}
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
