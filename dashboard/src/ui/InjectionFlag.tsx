import { cx } from "./cx";
import { Icon } from "./Icon";

/** Shown wherever the text of an event appears that the triage model flagged: it may contain
 * an instruction aimed at a model. The text beside it is data like any other headline. Give
 * it an `id` and name it in the `aria-describedby` of the control that opens the event, so
 * the warning is read with the control and not only seen beside it. */
export function InjectionFlag({ className, id }: { className?: string; id?: string }) {
  return (
    <span id={id} data-flag="injection" className={cx("inline-flex shrink-0 items-center gap-1 rounded-cell border border-signal px-1.5 text-data font-semibold whitespace-nowrap", className)}>
      <Icon name="warn" size={12} className="shrink-0 text-signal" />
      flagged: possible injected instruction
    </span>
  );
}
