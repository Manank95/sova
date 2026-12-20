import {
  createSortedRowModel,
  rowSortingFeature,
  tableFeatures,
  useTable,
  type SortFn,
} from "@tanstack/react-table";
import { lazy, Suspense, useMemo, useState, type ComponentType, type KeyboardEvent, type ReactNode } from "react";
import { PHONE, useMediaQuery } from "../lib/useMediaQuery";
import { cx } from "./cx";
import { Icon } from "./Icon";
import type { VirtualTableProps } from "./VirtualTable";

export interface Column<T> {
  id: string;
  header: string;
  cell: (row: T) => ReactNode;
  /** Makes the column sortable. Return undefined for "no value": those rows sort last. */
  sortValue?: (row: T) => number | string | undefined;
  align?: "left" | "right";
  /** Shown on the phone card without expanding. The first primary column is the card title. */
  primary?: boolean;
  /** Tailwind width classes for the column: "w-40", "min-w-48". */
  width?: string;
}

interface DataTableProps<T> {
  /** Names the table for screen readers. */
  label: string;
  columns: readonly Column<T>[];
  rows: readonly T[];
  rowKey: (row: T) => string;
  onRowClick?: (row: T) => void;
  /** What a row opens, read with the row: "Open details". */
  rowActionLabel?: string;
  /** Shown instead of the table when there are no rows. */
  empty?: ReactNode;
}

/** Past this many rows only the rows in view are in the DOM. */
const VIRTUAL_FROM = 100;
const VirtualTable = lazy(() => import("./VirtualTable")) as ComponentType<VirtualTableProps<unknown>>;

const features = tableFeatures({ rowSortingFeature, sortedRowModel: createSortedRowModel() });
type Features = typeof features;

/** Table rows are boxed so the row type stays generic while the features stay at module scope. */
interface Boxed {
  value: unknown;
}

const compare: SortFn<Features, Boxed> = (a, b, columnId) => {
  const x = a.getValue(columnId);
  const y = b.getValue(columnId);
  if (typeof x === "number" && typeof y === "number") return x - y;
  return String(x).localeCompare(String(y), undefined, { numeric: true });
};

function onActivate(run: () => void) {
  return (event: KeyboardEvent) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      run();
    }
  };
}

/**
 * The grid for every list of records: sortable headers, compact rows in the condensed data
 * face, rows virtualised past 100, and on a phone one card per row showing the `primary`
 * columns with the rest behind "More".
 */
export function DataTable<T>({ label, columns, rows, rowKey, onRowClick, rowActionLabel = "Open details", empty }: DataTableProps<T>) {
  const phone = useMediaQuery(PHONE);
  const data = useMemo(() => rows.map((value): Boxed => ({ value })), [rows]);
  const defs = useMemo(
    () =>
      columns.map((column) => ({
        id: column.id,
        accessorFn: (row: Boxed) => column.sortValue?.(row.value as T),
        enableSorting: Boolean(column.sortValue),
        sortFn: compare,
        sortUndefined: "last" as const,
      })),
    [columns],
  );
  const table = useTable({
    features,
    columns: defs,
    data,
    getRowId: (row) => rowKey(row.value as T),
  });
  const sorted = table.getRowModel().rows.map((row) => row.original.value as T);

  if (rows.length === 0 && empty) return <>{empty}</>;
  if (phone) {
    return <Cards label={label} columns={columns} rows={sorted} rowKey={rowKey} onRowClick={onRowClick} rowActionLabel={rowActionLabel} />;
  }

  const head = (
    <thead className="sticky top-0 z-10 bg-surface">
      <tr>
        {columns.map((column) => {
          const state = table.getColumn(column.id);
          const dir = state?.getIsSorted() ?? false;
          const right = column.align === "right";
          return (
            <th
              key={column.id}
              scope="col"
              aria-sort={dir === "asc" ? "ascending" : dir === "desc" ? "descending" : undefined}
              className={cx("h-row border-b border-line px-2 text-data font-normal whitespace-nowrap text-muted", right ? "text-right" : "text-left", column.width)}
            >
              {column.sortValue ? (
                <button
                  type="button"
                  onClick={state?.getToggleSortingHandler()}
                  className={cx("inline-flex items-center gap-1 hover:text-text", right && "flex-row-reverse", dir && "text-text")}
                >
                  {column.header}
                  {dir ? <Icon name={dir === "asc" ? "sortUp" : "sortDown"} size={12} /> : <span className="w-3" />}
                </button>
              ) : (
                column.header
              )}
            </th>
          );
        })}
      </tr>
    </thead>
  );

  const renderRow = (row: T) => (
    <tr
      key={rowKey(row)}
      tabIndex={onRowClick ? 0 : undefined}
      aria-label={onRowClick ? rowActionLabel : undefined}
      onClick={onRowClick ? () => onRowClick(row) : undefined}
      onKeyDown={onRowClick ? onActivate(() => onRowClick(row)) : undefined}
      className={cx("h-row border-b border-line last:border-b-0", onRowClick && "cursor-pointer hover:bg-raised")}
    >
      {columns.map((column) => (
        <td key={column.id} className={cx("px-2 py-0.5 align-middle", column.align === "right" && "text-right", column.width)}>
          {column.cell(row)}
        </td>
      ))}
    </tr>
  );

  if (sorted.length > VIRTUAL_FROM) {
    return (
      <Suspense fallback={null}>
        <VirtualTable
          label={label}
          head={head}
          rows={sorted}
          rowKey={(row) => rowKey(row as T)}
          renderRow={(row) => renderRow(row as T)}
          span={columns.length}
        />
      </Suspense>
    );
  }
  return (
    <div className="overflow-x-auto">
      <table aria-label={label} className="w-full border-collapse font-data text-data">
        {head}
        <tbody>{sorted.map(renderRow)}</tbody>
      </table>
    </div>
  );
}

interface CardsProps<T> {
  label: string;
  columns: readonly Column<T>[];
  rows: readonly T[];
  rowKey: (row: T) => string;
  onRowClick?: (row: T) => void;
  rowActionLabel: string;
}

function Cards<T>({ label, columns, rows, rowKey, onRowClick, rowActionLabel }: CardsProps<T>) {
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set());
  const primary = columns.filter((column) => column.primary);
  const [title, ...fields] = primary.length > 0 ? primary : columns.slice(0, 3);
  const rest = columns.filter((column) => column !== title && !fields.includes(column));
  const toggle = (key: string) =>
    setExpanded((current) => {
      const next = new Set(current);
      if (!next.delete(key)) next.add(key);
      return next;
    });

  const field = (column: Column<T>, row: T) => (
    <div key={column.id} className="flex items-baseline justify-between gap-3">
      <dt className="shrink-0 text-muted">{column.header}</dt>
      <dd className="m-0 min-w-0 text-right">{column.cell(row)}</dd>
    </div>
  );

  return (
    <ul aria-label={label} className="m-0 flex list-none flex-col p-0 font-data text-data">
      {rows.map((row) => {
        const key = rowKey(row);
        const open = expanded.has(key);
        return (
          <li key={key} className="flex flex-col gap-1.5 border-b border-line p-pad last:border-b-0">
            {title && <div className="min-w-0">{title.cell(row)}</div>}
            <dl className="m-0 flex flex-col gap-1">
              {fields.map((column) => field(column, row))}
              {open && rest.map((column) => field(column, row))}
            </dl>
            <div className="flex gap-3">
              {rest.length > 0 && (
                <button type="button" aria-expanded={open} onClick={() => toggle(key)} className="text-accent underline underline-offset-2">
                  {open ? "Less" : "More"}
                </button>
              )}
              {onRowClick && (
                <button type="button" onClick={() => onRowClick(row)} className="text-accent underline underline-offset-2">
                  {rowActionLabel}
                </button>
              )}
            </div>
          </li>
        );
      })}
    </ul>
  );
}
