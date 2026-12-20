import { useSyncExternalStore } from "react";

// One shared one-second clock for every countdown and elapsed timer on screen.
const listeners = new Set<() => void>();
let now = Date.now();
let timer: ReturnType<typeof setInterval> | null = null;

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  if (!timer) {
    now = Date.now();
    timer = setInterval(() => {
      now = Date.now();
      listeners.forEach((notify) => notify());
    }, 1000);
  }
  return () => {
    listeners.delete(listener);
    if (listeners.size === 0 && timer) {
      clearInterval(timer);
      timer = null;
    }
  };
}

/** Epoch milliseconds, updated every second while a component is subscribed. */
export function useNow(): number {
  return useSyncExternalStore(subscribe, () => now);
}
