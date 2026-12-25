import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { Performance } from "../../api/types";
import type { TimeChartProps } from "../../ui/TimeChart";
import { PerformanceView } from "./PerformanceView";

// The chart library draws on a canvas, which jsdom lacks: capture what the view hands it.
const drawn: TimeChartProps[] = [];
vi.mock("../../ui/TimeChart", () => ({
  default: (props: TimeChartProps) => {
    drawn.push(props);
    return <div role="img" aria-label={props.label} />;
  },
}));

const usd = (amount: string) => ({ amount, currency: "USD" });
const point = (t: string, since: number, rebased: number, benchmark: number) => ({ t, value: usd("0"), return_pct: since, rebased_pct: rebased, benchmark_pct: benchmark, drawdown_pct: Math.min(0, rebased) });

const DATA: Performance = {
  scope: "portfolio",
  key: null,
  range: "1m",
  value_kind: "equity",
  basis: "Equity recorded in portfolio_snapshots.",
  base_currency: "USD",
  benchmark: "SPY",
  denominator: usd("100000"),
  // Since inception the book is down 1.2%, but over this range it is up 0.8%.
  points: [point("2026-11-20T22:30:00Z", -2.0, 0, 0), point("2026-12-05T22:30:00Z", -1.5, 0.5, -1.1), point("2026-12-19T22:30:00Z", -1.2, 0.8, -2.4)],
  stats: { return_pct: 0.8, max_drawdown_pct: 0, hit_rate: null, closed_lots: 0, trades: 0, turnover_pct: null, traded: usd("0"), fees: usd("0"), sharpe: null, sharpe_n: 2 },
  notes: ["3 points over 30 days"],
};

function View() {
  const result = useQuery({ queryKey: ["perf"], queryFn: async () => DATA });
  return <PerformanceView result={result} name="Equity" range="1m" onRange={() => undefined} />;
}

describe("PerformanceView", () => {
  it("plots the return since the start of the range beside the benchmark, and keeps since-inception for the table", async () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <View />
      </QueryClientProvider>,
    );
    await screen.findByRole("img", { name: /return since the start of the range/ });
    const [line, benchmark] = drawn[drawn.length - 1]!.series;
    expect(line!.kind === "line" && line.points.map((entry) => entry.value)).toEqual([0, 0.5, 0.8]);
    expect(benchmark!.kind === "line" && benchmark.points.map((entry) => entry.value)).toEqual([0, -1.1, -2.4]);

    // The legend's figure is the last rebased point, which is the range's return.
    expect(screen.getByText(/^Equity, since /).parentElement!.textContent).toContain("▲ +0.80%");
    fireEvent.click(screen.getByRole("button", { name: "Every point as a table" }));
    const table = screen.getByRole("table");
    const headers = within(table).getAllByRole("columnheader").map((cell) => cell.textContent);
    expect(headers).toEqual(["Date", "Equity", "Since the range started", "Since inception", "SPY", "Drawdown"]);
    expect(within(within(table).getAllByRole("row")[3]!).getByText("▼ \u22121.20%")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "How this is measured" }));
    expect(screen.getByText("Equity recorded in portfolio_snapshots.")).toBeTruthy();
    expect(screen.getByText("3 points over 30 days")).toBeTruthy();
  });
});
