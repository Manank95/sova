import { useCallback, useState } from "react";
import { useMediaQuery } from "../lib/useMediaQuery";

export const RAIL_KEY = "sova_rail";
const WIDE = "(min-width: 1440px)";

function stored(): boolean | null {
  try {
    const value = localStorage.getItem(RAIL_KEY);
    return value === null ? null : value === "open";
  } catch {
    return null;
  }
}

/** Whether the left rail shows its labels. Until someone presses the button the window's width
 * decides; after that their choice holds in this browser at every width. */
export function useRail(): { open: boolean; toggle: () => void } {
  const wide = useMediaQuery(WIDE);
  const [choice, setChoice] = useState(stored);
  const open = choice ?? wide;
  const toggle = useCallback(() => {
    setChoice(!open);
    try {
      localStorage.setItem(RAIL_KEY, open ? "closed" : "open");
    } catch {
      // storage unavailable: the choice lasts for this page only
    }
  }, [open]);
  return { open, toggle };
}
