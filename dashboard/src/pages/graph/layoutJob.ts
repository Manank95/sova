import type { LayoutInput, LayoutOutput } from "./layout";

// One layout job per graph (M6): in a web worker when the browser has one, else the same
// function loaded on demand (tests, old browsers). The page runs it once and shares the
// result with the canvas, the legend and the list view.

let nextJob = 1;

export function runLayout(input: LayoutInput): { promise: Promise<LayoutOutput>; cancel: () => void } {
  if (typeof Worker === "undefined") {
    let cancelled = false;
    const promise = import("./layout").then(({ computeLayout }) => {
      if (cancelled) throw new Error("cancelled");
      return computeLayout(input);
    });
    return { promise, cancel: () => void (cancelled = true) };
  }
  const worker = new Worker(new URL("./layout.worker.ts", import.meta.url), { type: "module" });
  const id = nextJob++;
  const promise = new Promise<LayoutOutput>((resolve, reject) => {
    worker.onmessage = (event: MessageEvent<LayoutOutput & { id: number; error?: string }>) => {
      if (event.data.id !== id) return;
      if (event.data.error) reject(new Error(event.data.error));
      else resolve(event.data);
      worker.terminate();
    };
    worker.onerror = (event) => {
      reject(new Error(event.message || "the layout worker failed"));
      worker.terminate();
    };
  });
  worker.postMessage({ id, input });
  return { promise, cancel: () => worker.terminate() };
}
