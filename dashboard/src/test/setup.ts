import { cleanup, configure } from "@testing-library/react";
import { createElement } from "react";
import { afterEach, vi } from "vitest";

// The chart library draws on a canvas, which jsdom lacks (it throws from a rendering callback
// after the test has moved on). Every test gets a stand-in that carries the chart's label;
// a test that looks at what a view hands the chart mocks the module itself.
vi.mock("../ui/TimeChart", () => ({
  default: (props: { label: string }) => createElement("div", { role: "img", "aria-label": props.label, "data-chart": "" }),
}));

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
    // Under 1024 px the open chat dock is modal: a phone is, the desktop of these tests is not.
    if (query.includes("max-width: 1023px")) return phone;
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

// jsdom has no pointer capture or scrollIntoView; the select list uses both.
Object.assign(Element.prototype, { hasPointerCapture: () => false, setPointerCapture: () => undefined, releasePointerCapture: () => undefined, scrollIntoView: () => undefined });

// jsdom does not scroll; the router's scroll restoration calls this on every navigation.
vi.stubGlobal("scrollTo", () => undefined);

afterEach(() => {
  cleanup();
  setViewport("desktop");
  setReducedMotion(false);
  localStorage.clear();
  sessionStorage.clear();
});

// Dialogs, charts and the Markdown renderer load on demand; on a busy machine the first load of
// a chunk takes longer than the default second.
configure({ asyncUtilTimeout: 5000 });
