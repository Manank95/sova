import type { ReactNode } from "react";
import { PHONE, useMediaQuery } from "../lib/useMediaQuery";
import { cx } from "./cx";
import { Cards, type Column } from "./DataTable";

export interface TableGroup<T> {
  key: string;
  /** The group's name and its subtotals, on one line above its rows. */
  header: ReactNode;
  rows: readonly T[];
}

interface GroupedTableProps<T> {
  label: string;
  columns: readonly Column<T>[];
  groups: readonly TableGroup<T>[];
  rowKey: (row: T) => string;
  onRowClick?: (row: T) => void;
  rowActionLabel?: string;
}

/**
 * One table whose rows sit under group headings with subtotals, so the columns line up across
 * groups. Rows keep the server's order (a subtotal above re-sorted rows would mislead). On a
 * phone each group is a heading over cards.
 */
export function GroupedTable<T>({ label, columns, groups, rowKey, onRowClick, rowActionLabel = "Open details" }: GroupedTableProps<T>) {
  const phone = useMediaQuery(PHONE);
  if (phone) {
    return (
      <div aria-label={label}>
        {groups.map((group) => (
          <section key={group.key}>
            <div className="border-b border-line bg-raised px-pad py-1.5 font-data text-data">{group.header}</div>
            <Cards label={`${label}, ${group.key}`} columns={columns} rows={group.rows} rowKey={rowKey} onRowClick={onRowClick} rowActionLabel={rowActionLabel} />
          </section>
        ))}
      </div>
    );
  }
  return (
    <div className="sv-scroll @container relative overflow-x-auto">
      <table aria-label={label} className="w-full border-collapse font-data text-data">
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column.id} scope="col" className={cx("h-row border-b border-line px-2 font-normal whitespace-nowrap text-muted", column.align === "right" ? "text-right" : "text-left", column.width, column.className)}>
                {column.header}
              </th>
            ))}
          </tr>
        </thead>
        {groups.map((group) => (
          <tbody key={group.key}>
            <tr className="bg-raised">
              <th scope="rowgroup" colSpan={columns.length} className="h-row border-b border-line px-2 text-left font-normal">
                {group.header}
              </th>
            </tr>
            {group.rows.map((row) => (
              <tr
                key={rowKey(row)}
                tabIndex={onRowClick ? 0 : undefined}
                aria-label={onRowClick ? rowActionLabel : undefined}
                onClick={onRowClick ? () => onRowClick(row) : undefined}
                onKeyDown={
                  onRowClick
                    ? (event) => {
                        if (event.key === "Enter" || event.key === " ") {
                          event.preventDefault();
                          onRowClick(row);
                        }
                      }
                    : undefined
                }
                className={cx("border-b border-line", onRowClick && "cursor-pointer hover:bg-raised")}
              >
                {columns.map((column) => (
                  <td key={column.id} className={cx("px-2 py-1 align-top", column.align === "right" && "text-right", column.width, column.className)}>
                    {column.cell(row)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        ))}
      </table>
    </div>
  );
}
