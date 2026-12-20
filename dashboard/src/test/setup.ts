import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";

// jsdom has no matchMedia. Tests choose the viewport with `setViewport("phone" | "desktop")`.
let phone = false;

export function setViewport(kind: "phone" | "desktop"): void {
  phone = kind === "phone";
}

// Tests that need the still ticker switch this on with `setReducedMotion(true)`.
let reducedMotion = false;

export function setReducedMotion(on: boolean): void {
  reducedMotion = on;
}

vi.stubGlobal("matchMedia", (query: string) => ({
  media: query,
  get matches() {
    if (query.includes("prefers-reduced-motion")) return reducedMotion;
    // The chat dock sits beside the page from 1440 px: the desktop of these tests is that wide.
    if (query.includes("min-width: 1440px")) return !phone;
    return phone && query.includes("max-width: 639px");
  },
  addEventListener: () => undefined,
  removeEventListener: () => undefined,
}));

// jsdom has no ResizeObserver; the switch primitive measures itself with one.
vi.stubGlobal(
  "ResizeObserver",
  class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
);

// jsdom does not scroll; the router's scroll restoration calls this on every navigation.
vi.stubGlobal("scrollTo", () => undefined);

afterEach(() => {
  cleanup();
  setViewport("desktop");
  setReducedMotion(false);
  localStorage.clear();
  sessionStorage.clear();
});
