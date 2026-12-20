import { useCallback, useLayoutEffect, useRef } from "react";

/** A function whose identity never changes and that always runs the latest `fn`: lets a
 * memoised child keep its props equal while the parent re-renders. */
export function useStable<A extends unknown[], R>(fn: (...args: A) => R): (...args: A) => R {
  const latest = useRef(fn);
  useLayoutEffect(() => {
    latest.current = fn;
  });
  return useCallback((...args: A) => latest.current(...args), []);
}
