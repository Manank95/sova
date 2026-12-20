import { useSyncExternalStore } from "react";

/** True while the media query matches. Layout that CSS alone cannot express reads this. */
export function useMediaQuery(query: string): boolean {
  return useSyncExternalStore(
    (notify) => {
      const list = window.matchMedia(query);
      list.addEventListener("change", notify);
      return () => list.removeEventListener("change", notify);
    },
    () => window.matchMedia(query).matches,
  );
}

/** Below 640 px: the phone digest (plan §6.7). */
export const PHONE = "(max-width: 639px)";

/** The viewer asked for less motion: nothing that moves by itself (plan §6.7). */
export const REDUCED_MOTION = "(prefers-reduced-motion: reduce)";

export function useReducedMotion(): boolean {
  return useMediaQuery(REDUCED_MOTION);
}
