import type { ReactNode } from "react";
import "../styles/fonts-prose.css";

/**
 * Long-form reading text: the report serif at 17 px / 1.6 and a 68-character measure.
 * Imported directly (`ui/Prose`), not through the `ui` index, so the serif face ships only
 * with the screens that show prose.
 */
export function Prose({ children }: { children: ReactNode }) {
  return <div className="max-w-measure font-prose print:max-w-none text-prose text-text [&>p]:m-0 [&>p+p]:mt-4">{children}</div>;
}
