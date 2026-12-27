import { fireEvent, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { OWNER, renderAt, stubApi } from "./harness";

const row = (symbol: string, name: string, session: string, change: number) => ({ symbol, name, market: "US", close: 25187.15, change_pct: change, session });

describe("index closes", () => {
  it("are dated on the Desk, one date for all or one each", async () => {
    stubApi(OWNER, { "/api/v1/markets/indexes": [row("^IXIC", "Nasdaq", "2026-12-24", 0.63), row("^NSEI", "Nifty 50", "2026-12-23", -0.96)] });
    renderAt("/");
    const strip = await screen.findByLabelText("Index closes");
    expect(strip.textContent).toBe("Nasdaq, Dec 2425,187 ▲ +0.63%Nifty 50, Dec 2325,187 ▼ \u22120.96%");
  });

  it("are in the market hours menu too", async () => {
    stubApi(OWNER, {
      "/api/v1/markets/sessions": [{ market: "US", label: "NYSE", open: false, next_open: null, next_close: null, note: null, error: null }],
      "/api/v1/markets/indexes": [row("^IXIC", "Nasdaq", "2026-12-24", 0.63)],
    });
    renderAt("/settings/display");
    fireEvent.keyDown(await screen.findByRole("button", { name: /Market hours/ }), { key: "Enter" });
    expect(await within(await screen.findByRole("menu")).findByText("Dec 24")).toBeTruthy();
  });
});
