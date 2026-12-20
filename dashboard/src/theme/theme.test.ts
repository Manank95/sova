import { describe, expect, it } from "vitest";
import { DEFAULT_THEME } from "./sets";
import { applyTheme, loadTheme, sanitizeTheme, saveTheme, THEME_STORAGE_KEY } from "./theme";

describe("theme", () => {
  it("writes one data attribute per axis on the root element", () => {
    const root = document.createElement("html");
    applyTheme({ mode: "day", palette: "geist", font: "system", radius: "round", density: "comfortable", ticker: "off" }, root);
    expect(root.getAttribute("data-mode")).toBe("day");
    expect(root.getAttribute("data-palette")).toBe("geist");
    expect(root.getAttribute("data-font")).toBe("system");
    expect(root.getAttribute("data-radius")).toBe("round");
    expect(root.getAttribute("data-density")).toBe("comfortable");
  });

  it("keeps known values and replaces unknown ones with the defaults", () => {
    expect(sanitizeTheme({ mode: "day", palette: "neon", radius: 12 })).toEqual({ ...DEFAULT_THEME, mode: "day" });
    expect(sanitizeTheme("not an object")).toEqual(DEFAULT_THEME);
  });

  it("round-trips through localStorage and survives corrupt storage", () => {
    saveTheme({ ...DEFAULT_THEME, palette: "once" });
    expect(loadTheme().palette).toBe("once");
    localStorage.setItem(THEME_STORAGE_KEY, "{broken");
    expect(loadTheme()).toEqual(DEFAULT_THEME);
  });
});
