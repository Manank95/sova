import { Fragment, type ReactNode } from "react";
import type { ErrorExplanation } from "../api/errors";
import { Button } from "./Button";
import { cx } from "./cx";
import { Icon, type IconName } from "./Icon";

/** Renders text with `backtick` spans as code. The input is our own copy, never fetched text. */
function WithCode({ text }: { text: string }) {
  return (
    <>
      {text.split("`").map((part, i) => (
        <Fragment key={i}>{i % 2 === 1 ? <code>{part}</code> : part}</Fragment>
      ))}
    </>
  );
}

interface EmptyStateProps {
  title: string;
  /** What will appear here, or what to do to make it appear. */
  children?: ReactNode;
  icon?: IconName;
  action?: ReactNode;
  /** Sits inside a panel: less vertical space. */
  compact?: boolean;
}

export function EmptyState({ title, children, icon, action, compact = false }: EmptyStateProps) {
  return (
    <div className={cx("flex flex-col items-start gap-1.5", compact ? "py-1" : "max-w-measure p-6")}>
      {icon && <Icon name={icon} size={20} className="text-muted" />}
      <p className={cx("m-0 font-semibold", compact ? "text-ui" : "text-body")}>{title}</p>
      {children && <p className="m-0 text-ui text-muted">{children}</p>}
      {action && <div className="mt-2">{action}</div>}
    </div>
  );
}

interface ErrorStateProps {
  explanation: ErrorExplanation;
  onRetry?: () => void;
  compact?: boolean;
  children?: ReactNode;
}

/** Says what failed and how to fix it; never just "something went wrong". */
export function ErrorState({ explanation, onRetry, compact = false, children }: ErrorStateProps) {
  return (
    <div role="alert" className={cx("flex flex-col items-start gap-1.5", compact ? "py-1" : "max-w-measure p-6")}>
      <p className={cx("m-0 flex items-center gap-1.5 font-semibold", compact ? "text-ui" : "text-body")}>
        <Icon name="fault" className="shrink-0 text-fault" />
        {explanation.title}
      </p>
      <p className="m-0 text-ui text-muted">
        <WithCode text={explanation.hint} />
      </p>
      {children}
      {onRetry && (
        <Button className="mt-2" onClick={onRetry}>
          Try again
        </Button>
      )}
    </div>
  );
}

interface SkeletonProps {
  /** Tailwind size classes for the block: "h-row w-full". */
  className?: string;
}

/** A placeholder block while data loads. It is announced once by the region that owns it. */
export function Skeleton({ className }: SkeletonProps) {
  return (
    <div
      aria-hidden="true"
      className={cx(
        "animate-shimmer rounded-cell bg-[linear-gradient(90deg,var(--sv-raised)_30%,color-mix(in_oklab,var(--sv-raised)_60%,var(--sv-line))_50%,var(--sv-raised)_70%)] bg-[length:200%_100%]",
        className,
      )}
    />
  );
}

/** A stack of skeleton rows with one polite "loading" announcement. */
export function SkeletonRows({ rows = 4, label }: { rows?: number; label: string }) {
  return (
    <div role="status" className="flex flex-col gap-1.5">
      <span className="sr-only">{label}</span>
      {Array.from({ length: rows }, (_, i) => (
        <Skeleton key={i} className="h-row w-full" />
      ))}
    </div>
  );
}
