import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";

// jsdom has no matchMedia. Tests choose the viewport with `setViewport("phone" | "desktop")`.
let phone = false;

export function setViewport(kind: "phone" | "desktop"): void {
  phone = kind === "phone";
}

vi.stubGlobal("matchMedia", (query: string) => ({
  media: query,
  get matches() {
    return phone && query.includes("max-width: 639px");
  },
  addEventListener: () => undefined,
  removeEventListener: () => undefined,
}));

// jsdom does not scroll; the router's scroll restoration calls this on every navigation.
vi.stubGlobal("scrollTo", () => undefined);

afterEach(() => {
  cleanup();
  setViewport("desktop");
  localStorage.clear();
  sessionStorage.clear();
});
