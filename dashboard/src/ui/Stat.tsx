import type { ReactNode } from "react";

interface StatProps {
  label: string;
  children: ReactNode;
  /** A second line under the value: a comparison, a note. */
  sub?: ReactNode;
}

/** One figure of a compact strip: the label is quiet, the value carries the weight. */
export function Stat({ label, children, sub }: StatProps) {
  return (
    <div className="flex min-w-0 flex-col gap-0.5">
      <dt className="text-data text-muted">{label}</dt>
      <dd className="m-0 font-data text-body font-semibold whitespace-nowrap">{children}</dd>
      {sub && <dd className="m-0 font-data text-data text-muted whitespace-nowrap">{sub}</dd>}
    </div>
  );
}
