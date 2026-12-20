import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { setViewport } from "../test/setup";
import { DataTable, type Column } from "./DataTable";

interface Row {
  key: string;
  pnl: number | undefined;
  note: string;
}

const ROWS: Row[] = [
  { key: "beta", pnl: -5, note: "second" },
  { key: "alpha", pnl: 12, note: "first" },
  { key: "gamma", pnl: undefined, note: "third" },
];

const COLUMNS: Column<Row>[] = [
  { id: "key", header: "Strategy", primary: true, cell: (row) => row.key, sortValue: (row) => row.key },
  { id: "pnl", header: "P&L", primary: true, align: "right", cell: (row) => row.pnl ?? "none", sortValue: (row) => row.pnl },
  { id: "note", header: "Note", cell: (row) => row.note },
];

const table = (onRowClick?: (row: Row) => void) => (
  <DataTable label="Strategies" columns={COLUMNS} rows={ROWS} rowKey={(row) => row.key} onRowClick={onRowClick} />
);

describe("DataTable on a desktop", () => {
  it("renders a table and sorts by a column when its header is pressed", () => {
    render(table());
    const order = () => screen.getAllByRole("row").slice(1).map((row) => within(row).getAllByRole("cell")[0]!.textContent);
    expect(order()).toEqual(["beta", "alpha", "gamma"]);

    fireEvent.click(screen.getByRole("button", { name: "P&L" }));
    const first = order();
    fireEvent.click(screen.getByRole("button", { name: "P&L" }));
    const second = order();

    // One press sorts one way, the next the other; a row with no value stays last both times.
    expect(new Set([first.join(), second.join()])).toEqual(new Set(["beta,alpha,gamma", "alpha,beta,gamma"]));
    expect(screen.getByRole("columnheader", { name: "P&L" }).getAttribute("aria-sort")).toMatch(/ascending|descending/);
  });

  it("opens a row with the keyboard", () => {
    const open = vi.fn();
    render(table(open));
    fireEvent.keyDown(screen.getAllByRole("row")[1]!, { key: "Enter" });
    expect(open).toHaveBeenCalledWith(ROWS[0]);
  });
});

describe("DataTable on a phone", () => {
  it("renders one card per row with the primary columns and hides the rest behind More", () => {
    setViewport("phone");
    render(table());
    expect(screen.queryByRole("table")).toBeNull();
    const cards = screen.getAllByRole("listitem");
    expect(cards).toHaveLength(3);
    const card = within(cards[0]!);
    expect(card.getByText("beta")).toBeTruthy();
    expect(card.getByText("P&L")).toBeTruthy();
    expect(card.queryByText("second")).toBeNull();

    fireEvent.click(card.getByRole("button", { name: "More" }));
    expect(card.getByText("second")).toBeTruthy();
    expect(card.getByRole("button", { name: "Less" }).getAttribute("aria-expanded")).toBe("true");
  });

  it("shows the empty content instead of an empty list", () => {
    setViewport("phone");
    render(<DataTable label="Strategies" columns={COLUMNS} rows={[]} rowKey={(row) => row.key} empty={<p>No strategies</p>} />);
    expect(screen.getByText("No strategies")).toBeTruthy();
  });
});
