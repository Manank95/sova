import type { LayoutInput, LayoutOutput } from "./layout";

// One layout job per graph (M6): in a web worker when the browser has one and lets this page
// start it, else the same function loaded on demand (tests, old browsers, a policy that blocks
// workers). The page runs it once and shares the result with the canvas, the legend and the
// list view. The promise rejects when the layout itself fails; the page says so.

let nextJob = 1;

type Job = { promise: Promise<LayoutOutput>; cancel: () => void };

function inline(input: LayoutInput): Job {
  let cancelled = false;
  const promise = import("./layout").then(({ computeLayout }) => {
    if (cancelled) throw new Error("cancelled");
    return computeLayout(input);
  });
  return { promise, cancel: () => void (cancelled = true) };
}

export function runLayout(input: LayoutInput): Job {
  if (typeof Worker === "undefined") return inline(input);
  let worker: Worker;
  try {
    worker = new Worker(new URL("./layout.worker.ts", import.meta.url), { type: "module" });
  } catch {
    // The browser has workers but refused this one (a content security policy, a sandbox).
    return inline(input);
  }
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
    worker.onmessageerror = () => {
      reject(new Error("the layout worker's answer could not be read"));
      worker.terminate();
    };
  });
  try {
    worker.postMessage({ id, input });
  } catch (error) {
    worker.terminate();
    return { promise: Promise.reject(error instanceof Error ? error : new Error(String(error))), cancel: () => undefined };
  }
  return { promise, cancel: () => worker.terminate() };
}
