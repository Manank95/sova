import type { ReactNode } from "react";
import "../styles/fonts-prose.css";
import { cx } from "./cx";

/**
 * Long-form reading text: the report serif at 17 px / 1.6 and a 68-character measure
 * (`wide` leaves the width to what is inside).
 * Imported directly (`ui/Prose`), not through the `ui` index, so the serif face ships only
 * with the screens that show prose.
 */
export function Prose({ wide = false, children }: { wide?: boolean; children: ReactNode }) {
  return <div className={cx("font-prose text-prose text-text [&>p]:m-0 [&>p+p]:mt-4", !wide && "max-w-measure print:max-w-none")}>{children}</div>;
}
