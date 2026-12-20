import { describe, expect, it } from "vitest";
import { parseReportId } from "./reportRef";

describe("parseReportId", () => {
  it("reads the kind, date, market and variant a report id carries", () => {
    expect(parseReportId("long_term_screen/2026-12-20")).toEqual({ kind: "long_term_screen", date: "2026-12-20", market: undefined, variant: undefined });
    expect(parseReportId("stock_ideas/2026-12-18?market=US&variant=full")).toEqual({ kind: "stock_ideas", date: "2026-12-18", market: "US", variant: "full" });
  });

  it("refuses anything that is not kind/date", () => {
    expect(parseReportId("long_term_screen")).toBeNull();
    expect(parseReportId("../etc/2026-12-20/x")).toBeNull();
    expect(parseReportId("long_term_screen/yesterday")).toBeNull();
  });
});
