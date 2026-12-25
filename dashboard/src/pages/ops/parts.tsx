import type { ReactNode } from "react";
import { cost } from "../../shell/chat/explain";
import { Button, Icon, StatusDot, type DotShape, type Tone } from "../../ui";

/** Model spend in dollars: four places under ten cents, two otherwise. Not a book amount, so
 * hide-amounts does not apply (and only the owner reads this page). */
export const usd = (value: number | null | undefined): string => (typeof value === "number" ? cost(value) : "not recorded");

const count = new Intl.NumberFormat();
export const whole = (value: number): string => count.format(value);

/** "0.4s", "42s", "3m 05s": how long a run took. */
export function seconds(value: number | null | undefined): string {
  if (typeof value !== "number") return "";
  if (value < 10) return `${value.toFixed(1)}s`;
  const total = Math.round(value);
  return total < 60 ? `${total}s` : `${Math.floor(total / 60)}m ${String(total % 60).padStart(2, "0")}s`;
}

const RUN: Record<string, { word: string; tone: Tone; shape: DotShape }> = {
  succeeded: { word: "succeeded", tone: "gain", shape: "on" },
  failed: { word: "failed", tone: "fault", shape: "alert" },
  running: { word: "running", tone: "info", shape: "partial" },
};

/** A run's status: a shape and the word, never colour alone. */
export function RunStatus({ status }: { status: string }) {
  const known = RUN[status] ?? { word: status, tone: "neutral" as const, shape: "idle" as const };
  return (
    <span data-status={status} className="inline-flex items-center gap-1.5 whitespace-nowrap">
      <StatusDot tone={known.tone} shape={known.shape} label={known.word} />
      <span aria-hidden="true">{known.word}</span>
    </span>
  );
}

const CHECK: Record<string, { word: string; tone: Tone; shape: DotShape }> = {
  OK: { word: "Passed", tone: "gain", shape: "on" },
  WARN: { word: "Warning", tone: "signal", shape: "partial" },
  FAIL: { word: "Failed", tone: "fault", shape: "alert" },
  SKIP: { word: "Not run", tone: "neutral", shape: "idle" },
};

/** A system check's status in words; the CLI prints it as OK, WARN, FAIL or SKIP. */
export function CheckStatus({ status }: { status: string }) {
  const known = CHECK[status] ?? CHECK.SKIP!;
  return (
    <span data-status={status} className="inline-flex w-20 shrink-0 items-center gap-2 text-data">
      <StatusDot tone={known.tone} shape={known.shape} label={known.word} />
      <span aria-hidden="true">{known.word}</span>
    </span>
  );
}

/** The server's own sentences about a read (what is missing, what a figure leaves out). */
export function Notes({ notes }: { notes: readonly string[] }) {
  if (notes.length === 0) return null;
  return (
    <ul className="m-0 flex list-none flex-col gap-1 p-0 text-data text-muted">
      {notes.map((note) => (
        <li key={note} className="flex items-start gap-1.5">
          <Icon name="info" size={14} className="mt-px shrink-0 text-info" />
          <span className="min-w-0 [overflow-wrap:anywhere]">{note}</span>
        </li>
      ))}
    </ul>
  );
}

interface ReadAgainProps {
  /** What the button re-reads, in its own words: "Read the jobs again". */
  label: string;
  busy: boolean;
  onClick: () => void;
  /** Beside the button: when the data was read. */
  children?: ReactNode;
}

/** The line above a held read: when it was read, and the button that reads it again. */
export function ReadAgain({ label, busy, onClick, children }: ReadAgainProps) {
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
      <span className="min-w-0 flex-1 basis-56 text-data text-muted">{children}</span>
      <Button disabled={busy} onClick={onClick}>
        {busy ? "Reading" : label}
      </Button>
    </div>
  );
}
