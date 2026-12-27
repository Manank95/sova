import {
  createSortedRowModel,
  rowSortingFeature,
  tableFeatures,
  useTable,
  type SortFn,
} from "@tanstack/react-table";
import { Fragment, lazy, Suspense, useMemo, useState, type ComponentType, type KeyboardEvent, type ReactNode } from "react";
import { PHONE, useMediaQuery } from "../lib/useMediaQuery";
import { cx } from "./cx";
import { Help } from "./Help";
import { Icon } from "./Icon";
import { Live } from "./motion";
import type { VirtualTableProps } from "./VirtualTable";

export interface Column<T> {
  id: string;
  /** The column's name in plain words; also the field's label on a phone card. */
  header: string;
  /** What the column means, when the name alone does not say: shown on a "?" by the name. */
  help?: ReactNode;
  cell: (row: T) => ReactNode;
  /** Makes the column sortable. Return undefined for "no value": those rows sort last. */
  sortValue?: (row: T) => number | string | undefined;
  align?: "left" | "right";
  /** Shown on the phone card without expanding. The first primary column is the card title. */
  primary?: boolean;
  /** The phone card's title is this column, whatever its place among the primary ones (a
   * fill's name, with its time a field below it). Without one, the first primary column. */
  title?: boolean;
  /** On a phone card, leave this field out for a row where it has nothing to show (an error
   * column on a run that did not fail). The table keeps the empty cell. */
  blank?: (row: T) => boolean;
  /** Refreshed while it is looked at: a cell tints for a moment when its `sortValue` changes. */
  live?: boolean;
  /** Tailwind width classes for the column: "w-40", "min-w-48". */
  width?: string;
  /** Classes for the column's header and cells beyond its width. The table's scroll box is a
   * container, so a column can leave a narrow table: "hidden @min-[67rem]:table-cell". */
  className?: string;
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
  /** Detail shown under a row when its arrow is opened: a decision's risk checks. */
  expand?: (row: T) => ReactNode;
  /** What the arrow reveals, read with the row: "risk checks". */
  expandLabel?: string;
  /** Show cards above phone width too: a table whose cells hold long text does not fit a
   * narrow page as columns. */
  cards?: boolean;
}

/** The set of opened row keys and a toggle for one of them. */
function useOpenRows(): [ReadonlySet<string>, (key: string) => void] {
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set());
  const toggle = (key: string) =>
    setOpen((current) => {
      const next = new Set(current);
      if (!next.delete(key)) next.add(key);
      return next;
    });
  return [open, toggle];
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
 * The grid for every list of records: sortable headers, compact rows in the data
 * face, rows virtualised past 100, and on a phone one card per row showing the `primary`
 * columns with the rest behind "More".
 */
export function DataTable<T>({ label, columns, rows, rowKey, onRowClick, rowActionLabel = "Open details", empty, expand, expandLabel = "details", cards = false }: DataTableProps<T>) {
  const phone = useMediaQuery(PHONE);
  const [openRows, toggleRow] = useOpenRows();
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
  if (phone || cards) {
    return <Cards label={label} columns={columns} rows={sorted} rowKey={rowKey} onRowClick={onRowClick} rowActionLabel={rowActionLabel} expand={expand} />;
  }

  const head = (
    <thead className="sticky top-0 z-10 bg-surface">
      <tr>
        {expand && (
          <th scope="col" className="h-row w-7 border-b border-line">
            <span className="sr-only">Show {expandLabel}</span>
          </th>
        )}
        {columns.map((column) => {
          const state = table.getColumn(column.id);
          const dir = state?.getIsSorted() ?? false;
          const right = column.align === "right";
          return (
            <th
              key={column.id}
              scope="col"
              aria-sort={dir === "asc" ? "ascending" : dir === "desc" ? "descending" : undefined}
              className={cx("h-row border-b border-line px-3 text-data font-normal whitespace-nowrap text-muted first:pl-pad last:pr-pad", right ? "text-right" : "text-left", column.width, column.className)}
            >
              {column.sortValue ? (
                <button
                  type="button"
                  onClick={state?.getToggleSortingHandler()}
                  className={cx("inline-flex items-center gap-1 hover:text-text", right && "flex-row-reverse", dir && "text-text")}
                >
                  {column.header}
                  {dir ? <Icon name={dir === "asc" ? "sortUp" : "sortDown"} size={12} /> : null}
                </button>
              ) : (
                column.header
              )}
              {column.help && <Help about={column.header}>{column.help}</Help>}
            </th>
          );
        })}
      </tr>
    </thead>
  );

  const renderRow = (row: T) => {
    const key = rowKey(row);
    const open = openRows.has(key);
    return (
      <Fragment key={key}>
        <tr
          tabIndex={onRowClick ? 0 : undefined}
          aria-label={onRowClick ? rowActionLabel : undefined}
          onClick={onRowClick ? () => onRowClick(row) : undefined}
          onKeyDown={onRowClick ? onActivate(() => onRowClick(row)) : undefined}
          className={cx("h-row border-b border-line last:border-b-0", onRowClick && "cursor-pointer hover:bg-raised")}
        >
          {expand && (
            <td className="w-7 px-1 align-middle">
              <button
                type="button"
                aria-expanded={open}
                aria-label={`${open ? "Hide" : "Show"} ${expandLabel}`}
                onClick={(event) => {
                  event.stopPropagation();
                  toggleRow(key);
                }}
                className="inline-flex size-5 items-center justify-center rounded-cell text-muted hover:bg-raised hover:text-text"
              >
                <Icon name={open ? "chevronDown" : "chevronRight"} size={14} />
              </button>
            </td>
          )}
          {columns.map((column) => (
            <td key={column.id} className={cx("px-3 py-cell align-middle first:pl-pad last:pr-pad", column.align === "right" && "text-right", column.width, column.className)}>
              {column.live ? <Live value={column.sortValue?.(row)}>{column.cell(row)}</Live> : column.cell(row)}
            </td>
          ))}
        </tr>
        {expand && open && (
          <tr className="border-b border-line bg-bg">
            <td />
            <td colSpan={columns.length} className="px-3 py-3 font-ui">
              {expand(row)}
            </td>
          </tr>
        )}
      </Fragment>
    );
  };

  if (sorted.length > VIRTUAL_FROM) {
    return (
      <Suspense fallback={null}>
        <VirtualTable
          label={label}
          head={head}
          rows={sorted}
          rowKey={(row) => rowKey(row as T)}
          renderRow={(row) => renderRow(row as T)}
          span={columns.length + (expand ? 1 : 0)}
        />
      </Suspense>
    );
  }
  // `relative`: the scroll box is the containing block of visually hidden labels in its cells,
  // so a very wide row cannot push them (and the document's width) out past the page.
  return (
    <div className="sv-scroll @container relative overflow-x-auto">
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
  expand?: (row: T) => ReactNode;
}

/** Cards drawn at first and added by each "Show more": a phone has no windowed list (the
 * desktop's `VirtualTable` needs a fixed row height, which a card does not have), so a long
 * table is shown a screenful at a time and the count says how much is left. */
const CARD_PAGE = 50;

/** The phone form of a table: one card per row, the `primary` columns up front, the rest and
 * any expanded detail behind "More". Past 50 rows the rest come 50 at a time. */
export function Cards<T>({ label, columns, rows, rowKey, onRowClick, rowActionLabel, expand }: CardsProps<T>) {
  const [expanded, toggle] = useOpenRows();
  const [limit, setLimit] = useState(CARD_PAGE);
  const shown = rows.length > limit ? rows.slice(0, limit) : rows;
  const left = rows.length - shown.length;
  const primary = columns.filter((column) => column.primary);
  const lead = primary.length > 0 ? primary : columns.slice(0, 3);
  const title = lead.find((column) => column.title) ?? lead[0];
  const fields = lead.filter((column) => column !== title);
  const rest = columns.filter((column) => column !== title && !fields.includes(column));
  const field = (column: Column<T>, row: T) => (
    <div key={column.id} className="flex items-baseline justify-between gap-3">
      <dt className="shrink-0 text-muted">{column.header}</dt>
      {/* A short value sits at the right edge; one that wraps fills the line and reads from
          the left, like any paragraph. */}
      <dd className="m-0 flex min-w-0 justify-end">
        <span className="min-w-0 text-left">{column.cell(row)}</span>
      </dd>
    </div>
  );

  return (
    <>
    <ul aria-label={label} className="m-0 flex list-none flex-col p-0 font-data text-data">
      {shown.map((row) => {
        const key = rowKey(row);
        const open = expanded.has(key);
        return (
          <li key={key} className="flex flex-col gap-1.5 border-b border-line p-pad last:border-b-0">
            {title && <div className="min-w-0">{title.cell(row)}</div>}
            <dl className="m-0 flex flex-col gap-1">
              {fields.filter((column) => !column.blank?.(row)).map((column) => field(column, row))}
              {open && rest.filter((column) => !column.blank?.(row)).map((column) => field(column, row))}
            </dl>
            {open && expand && <div className="font-ui">{expand(row)}</div>}
            <div className="flex gap-3">
              {(rest.length > 0 || expand) && (
                <button type="button" aria-expanded={open} onClick={() => toggle(key)} className="inline-flex min-h-8 items-center text-accent underline underline-offset-2">
                  {open ? "Less" : "More"}
                </button>
              )}
              {onRowClick && (
                <button type="button" onClick={() => onRowClick(row)} className="inline-flex min-h-8 items-center text-accent underline underline-offset-2">
                  {rowActionLabel}
                </button>
              )}
            </div>
          </li>
        );
      })}
    </ul>
    {left > 0 && (
      <div className="flex flex-wrap items-center gap-3 border-t border-line p-pad font-data text-data">
        <button type="button" onClick={() => setLimit((current) => current + CARD_PAGE)} className="inline-flex min-h-8 items-center text-accent underline underline-offset-2">
          Show {Math.min(CARD_PAGE, left)} more
        </button>
        <span className="text-muted">
          {shown.length} of {rows.length} shown
        </span>
      </div>
    )}
    </>
  );
}
