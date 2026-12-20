import { useVirtualizer } from "@tanstack/react-virtual";
import { useRef, type ReactNode } from "react";

export interface VirtualTableProps<T> {
  label: string;
  head: ReactNode;
  rows: readonly T[];
  rowKey: (row: T) => string;
  renderRow: (row: T) => ReactNode;
  /** Column count, for the spacer rows. */
  span: number;
}

/**
 * The windowed body DataTable switches to past 100 rows: only the rows in view are in the DOM,
 * with spacer rows above and below. Loaded on demand, so short tables never fetch it.
 */
export default function VirtualTable<T>({ label, head, rows, rowKey, renderRow, span }: VirtualTableProps<T>) {
  const scroller = useRef<HTMLDivElement>(null);
  const virtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement: () => scroller.current,
    estimateSize: () => 28,
    getItemKey: (index) => rowKey(rows[index]!),
    overscan: 12,
  });
  const items = virtualizer.getVirtualItems();
  const before = items[0]?.start ?? 0;
  const after = virtualizer.getTotalSize() - (items[items.length - 1]?.end ?? 0);
  return (
    <div ref={scroller} className="sv-scroll @container max-h-[70dvh] overflow-auto">
      <table aria-label={label} aria-rowcount={rows.length} className="w-full border-collapse font-data text-data">
        {head}
        <tbody>
          {before > 0 && (
            <tr aria-hidden="true">
              <td colSpan={span} style={{ height: before }} />
            </tr>
          )}
          {items.map((item) => renderRow(rows[item.index]!))}
          {after > 0 && (
            <tr aria-hidden="true">
              <td colSpan={span} style={{ height: after }} />
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}
