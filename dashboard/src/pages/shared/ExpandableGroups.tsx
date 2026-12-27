import { Fragment, useState, type ReactNode } from "react";
import { PHONE, useMediaQuery } from "../../lib/useMediaQuery";
import { cx, Help, Icon, type Column, type TableGroup } from "../../ui";
import { Cards } from "../../ui/DataTable";

interface ExpandableGroupsProps<T> {
  label: string;
  columns: readonly Column<T>[];
  groups: readonly TableGroup<T>[];
  rowKey: (row: T) => string;
  onRowClick: (row: T) => void;
  rowActionLabel: string;
  /** Detail under a row, opened by its arrow. */
  expand: (row: T) => ReactNode;
  /** What the arrow reveals: "quantity and cost". */
  expandLabel: string;
}

/** `ui/GroupedTable` with an arrow on each row: one table under group headings, whose
 * second-order facts open below the row. */
export function ExpandableGroups<T>({ label, columns, groups, rowKey, onRowClick, rowActionLabel, expand, expandLabel }: ExpandableGroupsProps<T>) {
  const phone = useMediaQuery(PHONE);
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set());
  const toggle = (key: string) =>
    setOpen((current) => {
      const next = new Set(current);
      if (!next.delete(key)) next.add(key);
      return next;
    });

  if (phone) {
    return (
      <div aria-label={label}>
        {groups.map((group) => (
          <section key={group.key}>
            <div className="border-b border-line bg-raised px-pad py-item text-data">{group.header}</div>
            <Cards label={`${label}, ${group.key}`} columns={columns} rows={group.rows} rowKey={rowKey} onRowClick={onRowClick} rowActionLabel={rowActionLabel} expand={expand} />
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
            <th scope="col" className="h-row w-9 border-b border-line">
              <span className="sr-only">Show {expandLabel}</span>
            </th>
            {columns.map((column) => (
              <th key={column.id} scope="col" className={cx("h-row border-b border-line px-3 font-normal whitespace-nowrap text-muted last:pr-pad", column.align === "right" ? "text-right" : "text-left", column.width, column.className)}>
                {column.header}
                {column.help && <Help about={column.header}>{column.help}</Help>}
              </th>
            ))}
          </tr>
        </thead>
        {groups.map((group) => (
          <tbody key={group.key}>
            <tr className="bg-raised">
              <th scope="rowgroup" colSpan={columns.length + 1} className="h-row border-b border-line px-pad text-left font-normal">
                {group.header}
              </th>
            </tr>
            {group.rows.map((row) => {
              const key = rowKey(row);
              const shown = open.has(key);
              return (
                <Fragment key={key}>
                  <tr
                    tabIndex={0}
                    aria-label={rowActionLabel}
                    onClick={() => onRowClick(row)}
                    onKeyDown={(event) => {
                      if (event.target === event.currentTarget && (event.key === "Enter" || event.key === " ")) {
                        event.preventDefault();
                        onRowClick(row);
                      }
                    }}
                    className="cursor-pointer border-b border-line hover:bg-raised"
                  >
                    <td className="w-9 pl-2 align-middle">
                      <button
                        type="button"
                        aria-expanded={shown}
                        aria-label={`${shown ? "Hide" : "Show"} ${expandLabel}`}
                        onClick={(event) => {
                          event.stopPropagation();
                          toggle(key);
                        }}
                        className="inline-flex size-6 items-center justify-center rounded-cell text-muted hover:bg-line hover:text-text"
                      >
                        <Icon name={shown ? "chevronDown" : "chevronRight"} size={14} />
                      </button>
                    </td>
                    {columns.map((column) => (
                      <td key={column.id} className={cx("px-3 py-2 align-middle last:pr-pad", column.align === "right" && "text-right", column.width, column.className)}>
                        {column.cell(row)}
                      </td>
                    ))}
                  </tr>
                  {shown && (
                    <tr className="border-b border-line bg-bg">
                      <td />
                      <td colSpan={columns.length} className="px-3 py-3 font-ui">
                        {expand(row)}
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        ))}
      </table>
    </div>
  );
}
