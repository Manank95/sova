import type { ReactNode } from "react";

/**
 * Inline text we did not write (a headline, a model-written title or name) placed inside one
 * of our own sentences or controls. `<bdi>` isolates its direction, so a right-to-left
 * override character in it cannot reorder the words around it. Text only, as everywhere.
 */
export function Untrusted({ children, className }: { children: ReactNode; className?: string }) {
  return <bdi className={className}>{children}</bdi>;
}

/** The same isolation for a plain string (a tooltip, an accessible name, a toast): the text
 * between a first-strong isolate and its pop. */
export function isolate(text: string): string {
  return `\u2068${text}\u2069`;
}
