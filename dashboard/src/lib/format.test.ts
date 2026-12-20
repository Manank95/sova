import { describe, expect, it } from "vitest";
import { exchangeDay, formatAmount, formatExchangeTime, formatPrice } from "./format";

describe("money formatting", () => {
  it("groups each currency its own way whatever the browser's locale", () => {
    // en-US thousands for dollars, en-IN lakh grouping for rupees: fixed per currency.
    expect(formatAmount(1234567.5, "USD")).toBe("$1,234,568");
    expect(formatAmount(400833, "INR")).toBe("₹4,00,833");
    expect(formatAmount(12345678, "INR")).toBe("₹1,23,45,678");
    expect(formatPrice(934.1, "INR")).toBe("₹934.10");
    expect(formatAmount(12.5, "USD")).toBe("$12.50");
  });
});

describe("formatExchangeTime", () => {
  it("reads a row without an exchange zone in UTC and says UTC", () => {
    expect(formatExchangeTime("2026-12-18T14:30:00Z", null)).toMatch(/14:30 UTC$/);
    expect(formatExchangeTime("2026-12-18T14:30:00Z", undefined)).toMatch(/14:30 UTC$/);
    expect(formatExchangeTime("2026-12-18T08:00:00Z", "Not/A_Zone")).toMatch(/08:00 UTC$/);
  });

  it("follows daylight saving in New York: the open is 09:30 in July and in December", () => {
    expect(formatExchangeTime("2026-07-15T13:30:00Z", "America/New_York")).toMatch(/09:30 ET$/);
    expect(formatExchangeTime("2026-12-15T14:30:00Z", "America/New_York")).toMatch(/09:30 ET$/);
    // The night the clocks go back (1 Nov 2026): 05:30 UTC is 01:30 EDT, 06:30 UTC is 01:30 EST.
    expect(formatExchangeTime("2026-11-01T05:30:00Z", "America/New_York")).toMatch(/01:30 ET$/);
    expect(formatExchangeTime("2026-11-01T06:30:00Z", "America/New_York")).toMatch(/01:30 ET$/);
  });

  it("uses the zone the API sends, with a short name where it has one", () => {
    expect(formatExchangeTime("2026-11-25T03:45:00Z", "Asia/Kolkata")).toMatch(/09:15 IST$/);
    expect(formatExchangeTime("2026-12-18T15:00:00Z", "America/Chicago")).toMatch(/09:00 CT$/);
    expect(formatExchangeTime("2026-12-18T08:00:00Z", "Europe/Berlin")).toMatch(/09:00 Europe\/Berlin$/);
  });

  it("puts a daily bar and a fill later that session on the same exchange day", () => {
    expect(exchangeDay("2026-12-17T18:30:00Z", "Asia/Kolkata")).toBe("2026-12-18");
    expect(exchangeDay("2026-12-18T04:15:00Z", "Asia/Kolkata")).toBe("2026-12-18");
    expect(exchangeDay("2026-12-18T23:30:00Z", null)).toBe("2026-12-18");
  });
});
