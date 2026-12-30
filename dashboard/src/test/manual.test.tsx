import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { ManualAccount, ManualQuote } from "../api/types";
import { read, waitWords, type Entry } from "../pages/manual/words";
import { FAMILY, inr, OWNER, renderAt, stubApi, usd } from "./harness";

// The owner's manual account: what the ticket sends, and what it says while it does.

const QUOTE: ManualQuote = { symbol: "AAPL", name: "Apple Inc.", exchange: "NASDAQ", currency: "USD", asset_class: "equity", price: usd("200.00"), price_at: "2026-12-29T16:00:00Z", source: "yfinance", change_pct: 1.2, market_open: true, opens_at: null, tradable: true, reason: "", stale: "", step: "0.0001", rate: 1, fee_bps: 0, fee_fixed: 0, held: "3", sellable: "3", free_cash: usd("1000.00") };
const COIN: ManualQuote = { ...QUOTE, symbol: "BTC-USD", price: usd("50000.00"), asset_class: "crypto", step: "0.00000001", fee_bps: 25 };
const NSE: ManualQuote = { ...QUOTE, symbol: "TCS.NS", currency: "INR", price: inr("3000.00"), step: "1", rate: 1 / 90, fee_bps: 11.5, fee_fixed: 16 };
const HOLDING = { symbol: "AAPL", name: "Apple Inc.", exchange: "NASDAQ", market: "US", currency: "USD", quantity: "3", sellable: "3", avg_cost: usd("180.00"), price: usd("200.00"), price_source: "live" as const, price_at: QUOTE.price_at, price_note: "", market_open: true, change_pct: 1.2, value: usd("600.00"), gain: usd("60.00"), gain_pct: 11.1, day: usd("7.10") };
const ACCOUNT: ManualAccount = { open: true, as_of: "2026-12-29T16:00:05Z", default_amount: usd("10000.00"), opened_at: "2026-12-28T16:00:00Z", started_with: usd("1540.00"), value: usd("1600.00"), cash: usd("1000.00"), free_cash: usd("1000.00"), invested: usd("600.00"), gain: usd("60.00"), gain_pct: 3.9, day: usd("7.10"), realized: usd("0.00"), holdings: [HOLDING], waiting: [], any_market_open: true, notes: [] };
const BASE = { "/api/v1/manual": ACCOUNT, "/api/v1/manual/values": [], "/api/v1/manual/trades": { items: [], next_cursor: null }, "/api/v1/manual/quote*": QUOTE };
const DONE = { ok: true, audit_id: 7, detail: "o-1", after: { status: "filled", symbol: "AAPL", side: "buy", quantity: "2", price: "200.00", currency: "USD" } };
const orders = (sent: { method: string; path: string }[]) => sent.filter((request) => request.method === "POST" && request.path === "/api/v1/manual/orders");
const long = { timeout: 4000 };

describe("the order ticket", () => {
  it("sends the order it names, with the price that was on the screen", async () => {
    const sent = stubApi(OWNER, { ...BASE, "/api/v1/manual/orders": DONE });
    renderAt("/manual?symbol=AAPL");
    fireEvent.change(await screen.findByLabelText("Shares", {}, long), { target: { value: "2" } });
    expect(screen.getByText("Cost, about").nextSibling?.textContent).toBe("$400.00");
    fireEvent.click(screen.getByRole("button", { name: "Buy 2 AAPL" }));
    expect(await screen.findByText(/Bought 2 AAPL at \$200\.00/)).toBeTruthy();
    expect(orders(sent)[0]).toMatchObject({ body: { symbol: "AAPL", side: "buy", order_type: "market", quantity: "2", shown_price: "200.00", note: "" } });
  });

  it("opens a holding as a sale, and does not offer more than there is", async () => {
    stubApi(OWNER, BASE);
    renderAt("/manual");
    fireEvent.click((await screen.findByText("$180.00", {}, long)).closest("tr")!);
    fireEvent.click(await screen.findByRole("button", { name: "Sell all of it" }, long));
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Sell 3 AAPL" }).disabled).toBe(false);
    fireEvent.change(screen.getByLabelText("Shares"), { target: { value: "4" } });
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Sell 4 AAPL" }).disabled).toBe(true);
  });

  it("repeats the very same request when no answer came, under the same key", async () => {
    let up = false;
    const sent = stubApi(OWNER, {
      ...BASE,
      "/api/v1/manual/orders": () => {
        if (!up) throw new Error("gone");
        return DONE;
      },
    });
    renderAt("/manual?symbol=AAPL");
    fireEvent.change(await screen.findByLabelText("Shares", {}, long), { target: { value: "2" } });
    fireEvent.click(screen.getByRole("button", { name: "Buy 2 AAPL" }));
    const again = await screen.findByRole("button", { name: "Try again" });
    expect(screen.getByLabelText<HTMLInputElement>("Shares").closest("fieldset")!.disabled).toBe(true);
    // Neither another ticker nor a holding can take its place meanwhile.
    expect(screen.getByLabelText<HTMLInputElement>("Ticker").closest("fieldset")!.disabled).toBe(true);
    fireEvent.click(screen.getByText("$180.00").closest("tr")!);
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Try again" }));
    up = true;
    fireEvent.click(again);
    await screen.findByText(/Bought 2 AAPL/);
    const [first, second] = orders(sent) as { headers?: Record<string, string>; body?: unknown }[];
    expect(second!.headers!["Idempotency-Key"]).toBe(first!.headers!["Idempotency-Key"]);
    expect(second!.body).toEqual(first!.body);
  });

  it("can still be repeated when the account already shows it went through", async () => {
    let answers = 0;
    let quote = QUOTE;
    const sent = stubApi(OWNER, {
      ...BASE,
      "/api/v1/manual/quote*": () => quote,
      "/api/v1/manual/orders": () => {
        answers += 1;
        if (answers === 1) throw new Error("gone");
        if (answers === 2) return { status: 503, detail: "manual: no live price for AAPL right now" };
        return { ...DONE, replayed: true, after: { ...DONE.after, side: "sell", quantity: "3" } };
      },
    });
    const { queryClient } = renderAt("/manual");
    fireEvent.click((await screen.findByText("$180.00", {}, long)).closest("tr")!);
    fireEvent.click(await screen.findByRole("button", { name: "Sell all of it" }, long));
    fireEvent.click(screen.getByRole("button", { name: "Sell 3 AAPL" }));
    await screen.findByRole("button", { name: "Try again" });
    quote = { ...QUOTE, held: "0", sellable: "0" }; // the lost order did sell them
    await queryClient.invalidateQueries({ queryKey: ["manual", "quote"] });
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await screen.findByText(/no live price for AAPL right now\. Trying again is safe/);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText(/Sold 3 AAPL/)).toBeTruthy();
    expect(new Set(orders(sent).map((request) => (request as unknown as { headers: Record<string, string> }).headers["Idempotency-Key"])).size).toBe(1);
  });

  it("starts as a buy when another ticker is typed after opening a holding, and clears a size when its unit changes", async () => {
    stubApi(OWNER, { ...BASE, "/api/v1/manual/quote*": (request: { path: string }) => (request.path.endsWith("BTC-USD") ? COIN : QUOTE) });
    renderAt("/manual");
    fireEvent.click((await screen.findByText("$180.00", {}, long)).closest("tr")!);
    await screen.findByRole("button", { name: "Sell AAPL" }, long);
    fireEvent.change(screen.getByLabelText("Ticker"), { target: { value: "btc-usd" } });
    await screen.findByRole("button", { name: "Buy BTC-USD" }, long);
    fireEvent.change(screen.getByLabelText("Units"), { target: { value: "0.01" } });
    fireEvent.click(within(screen.getByRole("group", { name: "Size in" })).getByRole("button", { name: "USD" }));
    expect(screen.getByLabelText<HTMLInputElement>("Amount, USD").value).toBe("");
  });

  it("says in the server's words why nothing was traded", async () => {
    stubApi(OWNER, { ...BASE, "/api/v1/manual/orders": { status: 409, detail: "manual: the price moved from 200.00 to 205.00 USD while you were deciding" } });
    renderAt("/manual?symbol=AAPL");
    fireEvent.change(await screen.findByLabelText("Shares", {}, long), { target: { value: "2" } });
    fireEvent.click(screen.getByRole("button", { name: "Buy 2 AAPL" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Nothing was changed: the price moved from 200.00 to 205.00 USD while you were deciding.");
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Buy 2 AAPL" }).disabled).toBe(false);
  });
});

const entry = (patch: Partial<Entry>): Entry => ({ side: "buy", kind: "market", unit: "shares", size: "1", level: "", ...patch });

describe("what the ticket says an order will come to", () => {
  it("fits an amount with its fee, in steps the market trades", () => {
    const coin = read(COIN, entry({ unit: "money", size: "1000" })).order!;
    expect(coin.total).toBeLessThanOrEqual(1000);
    expect(coin.total).toBeGreaterThan(999.9);
    expect(read(NSE, entry({ unit: "money", size: "100" })).order).toMatchObject({ quantity: 2 });
    expect(read(QUOTE, entry({ unit: "money", size: "600" })).order!.quantity).toBeCloseTo(3, 8);
    for (const size of ["", "0", "-1", "abc"]) expect(read(QUOTE, entry({ size })).order).toBeNull();
  });

  it("sizes a limit whose price is already there at the live price, as the server does", () => {
    const there = read(QUOTE, entry({ kind: "limit", level: "400", unit: "money", size: "800" }));
    expect(there.order!.quantity).toBeCloseTo(4, 8);
    expect(there.note).toBe("The price is already there, so this trades now at the live price.");
    const waits = read(QUOTE, entry({ kind: "limit", level: "100", unit: "money", size: "800" }));
    expect(waits.order!.quantity).toBeCloseTo(8, 8);
    expect(waits.note).toBe("This order waits for its price.");
  });

  it("says what stands in the way", () => {
    const why = (quote: ManualQuote, patch: Partial<Entry>) => read(quote, entry(patch)).problem;
    expect(why(NSE, { unit: "money", size: "10" })).toMatch(/^That is less than the smallest order, about \$33\./);
    expect(why(NSE, { size: "1.5" })).toBe("India trades whole shares only.");
    expect(why(QUOTE, { size: "0.00001" })).toBe("AAPL trades in steps of 0.0001.");
    expect(why(QUOTE, { size: "6" })).toBe("That is more than the $1,000.00 you have free.");
    expect(why(QUOTE, { side: "sell", kind: "stop", level: "250" })).toBe("The price is already at or below that. Sell at the live price instead.");
    const quiet = { ...QUOTE, stale: "AAPL last traded 45 minutes ago, so there is no live price to trade at" };
    expect(why(quiet, {})).toMatch(/45 minutes ago/);
    expect(why(quiet, { kind: "limit", level: "150" })).toBeNull();
    // What a split left matches no step, and may still be sold whole.
    expect(why({ ...QUOTE, held: "3.3333333", sellable: "3.3333333" }, { side: "sell", size: "3.3333333" })).toBeNull();
  });
});

describe("waiting orders", () => {
  it("say what they wait for", () => {
    const row = { currency: "USD", market_open: true, opens_at: null, at: usd("90.00") };
    expect(waitWords({ ...row, side: "buy", order_type: "limit" })).toBe("if the price falls to $90.00");
    expect(waitWords({ ...row, side: "sell", order_type: "limit" })).toBe("if the price rises to $90.00");
    expect(waitWords({ ...row, side: "sell", order_type: "stop" })).toBe("if the price falls to $90.00");
    expect(waitWords({ ...row, side: "buy", order_type: "market", at: null })).toBe("at the next check, within a minute");
    expect(waitWords({ ...row, side: "buy", order_type: "market", at: null, market_open: false })).toBe("when the market opens");
  });

  it("can be taken back", async () => {
    const order = { id: "o-9", placed_at: "2026-12-29T16:00:00Z", symbol: "AAPL", name: "Apple Inc.", currency: "USD", side: "buy" as const, order_type: "limit" as const, quantity: "5", at: usd("90.00"), price: usd("200.00"), reserved: usd("450.00"), market_open: true, opens_at: null, note: "" };
    const sent = stubApi(OWNER, { ...BASE, "/api/v1/manual": { ...ACCOUNT, waiting: [order] }, "/api/v1/manual/orders/o-9": { ok: true, audit_id: 8, detail: "o-9" } });
    renderAt("/manual");
    fireEvent.click(await screen.findByRole("button", { name: "Cancel the order to buy 5 AAPL" }, long));
    await waitFor(() => expect(sent.some((request) => request.method === "DELETE" && request.path === "/api/v1/manual/orders/o-9")).toBe(true));
  });
});

describe("the account", () => {
  it("is opened with an amount", async () => {
    const sent = stubApi(OWNER, { ...BASE, "/api/v1/manual": { ...ACCOUNT, open: false }, "/api/v1/manual/account": { ok: true, audit_id: 1, detail: "p-1" } });
    renderAt("/manual");
    fireEvent.click(await screen.findByRole("button", { name: "Open account" }, long));
    await waitFor(() => expect(sent.find((request) => request.path === "/api/v1/manual/account")?.body).toEqual({ amount: "10000" }));
  });

  it("announces the amount it was really opened with, after a retry", async () => {
    let up = false;
    const sent = stubApi(OWNER, {
      ...BASE,
      "/api/v1/manual": { ...ACCOUNT, open: false },
      "/api/v1/manual/account": () => {
        if (!up) throw new Error("gone");
        return { ok: true, audit_id: 1, detail: "p-1", after: { amount: "10000.00", currency: "USD" } };
      },
    });
    renderAt("/manual");
    fireEvent.click(await screen.findByRole("button", { name: "Open account" }, long));
    const again = await screen.findByRole("button", { name: "Try again" });
    expect(screen.getByLabelText("Starting amount, USD").closest("fieldset")!.disabled).toBe(true);
    up = true;
    fireEvent.click(again);
    expect(await screen.findByText(/open with \$10,000 of paper money/)).toBeTruthy();
    expect(sent.filter((request) => request.path === "/api/v1/manual/account").map((request) => request.body)).toEqual([{ amount: "10000" }, { amount: "10000" }]);
  });

  it("is the owner's alone", async () => {
    const sent = stubApi(FAMILY, BASE);
    renderAt("/manual");
    expect(await screen.findByText("The manual account is the owner's own", {}, long)).toBeTruthy();
    expect(sent.some((request) => request.path.startsWith("/api/v1/manual"))).toBe(false);
    expect(within(document.body).queryByRole("link", { name: "Manual" })).toBeNull();
  });
});
