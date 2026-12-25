import type { ReactNode } from "react";
import { cx, Disclosure, Help } from "../../ui";

interface GroupProps {
  title: string;
  /** One plain sentence, always in view. */
  note: ReactNode;
  /** The rules behind it, for someone who asks: opens from the question mark. */
  help?: ReactNode;
  className?: string;
  children: ReactNode;
}

/** One queue or list of the Review page: its name, what it is, and its items. */
export function Group({ title, note, help, className, children }: GroupProps) {
  return (
    <section aria-label={title} className={cx("flex min-w-0 flex-col gap-3", className)}>
      <div>
        <h2 className="m-0 flex items-center gap-1.5 text-body font-semibold">
          {title}
          {help && <Help about={title}>{help}</Help>}
        </h2>
        <p className="m-0 mt-0.5 max-w-[80ch] text-data text-muted">{note}</p>
      </div>
      {children}
    </section>
  );
}

interface QueueProps<T> {
  items: readonly T[];
  idOf: (item: T) => string;
  /** The line a folded item shows. */
  summary: (item: T) => ReactNode;
  children: (item: T) => ReactNode;
}

/**
 * Items to decide, one at a time: the first is open and the rest are one line each until they
 * are opened. A single item is simply shown.
 */
export function OneAtATime<T>({ items, idOf, summary, children }: QueueProps<T>) {
  const [first, ...rest] = items;
  if (first === undefined) return null;
  return (
    <ul className="m-0 flex list-none flex-col gap-gap p-0">
      <li key={idOf(first)}>{children(first)}</li>
      {rest.map((item) => (
        <li key={idOf(item)}>
          <Disclosure boxed summary={<span className="text-ui text-text">{summary(item)}</span>}>
            {children(item)}
          </Disclosure>
        </li>
      ))}
    </ul>
  );
}
