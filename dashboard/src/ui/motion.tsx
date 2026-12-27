import { useEffect, useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from "react";
import { REDUCED_MOTION } from "../lib/useMediaQuery";
import { cx } from "./cx";

// The kit's four moving parts. Each one moves because something changed, once, and costs
// nothing at rest: no timers, no frames, no extra elements around a still figure.

const OUT = "cubic-bezier(0.22, 1, 0.36, 1)";

/** True when nothing should move: the viewer asked for less, or the tab is not looked at. */
export const still = (): boolean => window.matchMedia(REDUCED_MOTION).matches || document.hidden;

/** Whether the last input was a pointer. Nothing slides for a key: it would lag behind it. */
let pointer = true;
if (typeof document !== "undefined") {
  const passive = { capture: true, passive: true };
  document.addEventListener("pointermove", () => (pointer = true), passive);
  document.addEventListener("pointerdown", () => (pointer = true), passive);
  document.addEventListener("keydown", () => (pointer = false), passive);
}

/**
 * Closing that can be seen. The owners of our dialogs stop rendering them when told to close, so
 * a dialog first shows itself closed for as long as its exit takes and then tells them.
 */
export function useGentleClose(open: boolean, onOpenChange: (open: boolean) => void, ms: number): [shown: boolean, close: () => Promise<void>] {
  const [leaving, setLeaving] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);
  const close = async () => {
    if (ms > 0 && !still() && "getAnimations" in Element.prototype) {
      setLeaving(true);
      await new Promise((next) => (timer.current = setTimeout(next, ms)));
      setLeaving(false);
    }
    onOpenChange(false);
  };
  return [open && !leaving, close];
}

interface GlideProps {
  /** The positioned box the highlight moves in; the items in it are `relative`, to sit above. */
  box: RefObject<HTMLElement | null>;
  /** Finds the item to sit under. */
  selector: string;
  /** The choice the box shows: the highlight follows when it changes. */
  on?: string;
  /** Follow this attribute of the items instead of `on` (a menu's highlighted row). */
  watch?: string;
  className: string;
}

/** The highlight of a set of choices: one element that slides to the chosen item under a
 * pointer, and is simply there for the keyboard. */
export function Glide({ box, selector, on, watch, className }: GlideProps) {
  const mark = useRef<HTMLSpanElement>(null);
  const last = useRef<{ x: number; y: number; w: number; h: number } | null>(null);

  const place = (follow: boolean) => {
    const slide = follow && pointer;
    const element = mark.current;
    const item = box.current?.querySelector<HTMLElement>(selector);
    if (!element) return;
    if (!item) {
      element.hidden = true;
      last.current = null;
      return;
    }
    const next = { x: item.offsetLeft, y: item.offsetTop, w: item.offsetWidth, h: item.offsetHeight };
    const from = last.current;
    last.current = next;
    element.hidden = false;
    element.style.width = `${next.w}px`;
    element.style.height = `${next.h}px`;
    element.style.transform = `translate(${next.x}px, ${next.y}px)`;
    if (!slide || !from || !next.w || !next.h || still() || (from.x === next.x && from.y === next.y)) return;
    // Laid out once at its new place, then moved there from the old one on the compositor.
    element.animate?.([{ transform: `translate(${from.x}px, ${from.y}px) scale(${from.w / next.w}, ${from.h / next.h})` }, { transform: `translate(${next.x}px, ${next.y}px) scale(1, 1)` }], { duration: watch ? 120 : 200, easing: OUT });
  };

  useLayoutEffect(() => place(true), [on]);
  useEffect(() => {
    const element = box.current;
    if (!element) return;
    // Fonts, density and a narrower page change the items' sizes without a new choice.
    const sizes = new ResizeObserver(() => place(false));
    sizes.observe(element);
    for (const item of element.children) if (item !== mark.current) sizes.observe(item);
    if (!watch) return () => sizes.disconnect();
    const marks = new MutationObserver(() => place(true));
    marks.observe(element, { attributes: true, attributeFilter: [watch], subtree: true });
    place(false);
    return () => {
      sizes.disconnect();
      marks.disconnect();
    };
  }, [watch]);

  return <span ref={mark} hidden aria-hidden="true" className={cx("pointer-events-none absolute top-0 left-0 origin-top-left", className)} />;
}

const ROLL_MS = 260;
const isDigit = (char: string | undefined) => char !== undefined && char >= "0" && char <= "9";

/** A headline figure whose changed digits roll to the new ones, up when it grew. At rest it is
 * plain text; while it rolls a screen reader has the new figure whole. */
export function Rolling({ text, value }: { text: string; value: number }) {
  const [now, setNow] = useState<{ text: string; value: number; from: string | null; up: boolean }>({ text, value, from: null, up: true });
  if (now.text !== text) setNow({ text, value, from: still() ? null : now.text, up: value >= now.value });
  const { from } = now;
  useEffect(() => {
    if (from === null) return;
    const timer = setTimeout(() => setNow((held) => ({ ...held, from: null })), ROLL_MS);
    return () => clearTimeout(timer);
  }, [from, text]);
  if (from === null || now.text !== text) return <>{text}</>;
  return (
    <span className={now.up ? "[--roll:1]" : "[--roll:-1]"}>
      <span className="sr-only">{text}</span>
      <span aria-hidden="true">
        {[...text].map((char, index) => {
          // Lined up from the right, so 9,999 to 10,000 compares units with units.
          const old = from[from.length - (text.length - index)];
          if (char === old || !isDigit(char) || !isDigit(old)) return <span key={index}>{char}</span>;
          return (
            <span key={index} className="relative inline-block [clip-path:inset(0)]">
              <span className="inline-block animate-roll-in">{char}</span>
              <span className="absolute inset-0 animate-roll-out">{old}</span>
            </span>
          );
        })}
      </span>
    </span>
  );
}

/** A figure in a table that is refreshed while it is looked at: a short tint when it changes. */
export function Live({ value, children }: { value: number | string | undefined; children: ReactNode }) {
  const box = useRef<HTMLSpanElement>(null);
  const seen = useRef(value);
  useEffect(() => {
    if (seen.current === value) return;
    seen.current = value;
    if (still()) return;
    const tint = getComputedStyle(document.documentElement).getPropertyValue("--sv-accent").trim();
    box.current?.animate?.([{ backgroundColor: `color-mix(in oklab, ${tint} 28%, transparent)` }, { backgroundColor: "transparent" }], { duration: 700, easing: "ease-out" });
  }, [value]);
  return (
    <span ref={box} className="-mx-1 inline-block rounded-cell px-1">
      {children}
    </span>
  );
}

const LEAVE_MS = 220;

/** A list that keeps an item for a moment after it has gone, so it can fold away.
 * `items` comes from props or state: an array built in the same render would never settle. */
export function useLeaving<T>(items: readonly T[], idOf: (item: T) => string): { item: T; leaving: boolean }[] {
  const [held, setHeld] = useState<{ source: readonly T[]; rows: { item: T; leaving: boolean }[] }>(() => ({ source: items, rows: items.map((item) => ({ item, leaving: false })) }));
  let rows = held.rows;
  if (held.source !== items) {
    const ids = new Set(items.map(idOf));
    const next = items.map((item) => ({ item, leaving: false }));
    // Each one that left keeps its place: after the item it followed.
    if (!still()) held.rows.forEach((row, index) => !ids.has(idOf(row.item)) && next.splice(Math.min(index, next.length), 0, { item: row.item, leaving: true }));
    rows = next;
    setHeld({ source: items, rows });
  }
  const gone = rows.some((row) => row.leaving);
  useEffect(() => {
    if (!gone) return;
    const timer = setTimeout(() => setHeld((now) => ({ ...now, rows: now.rows.filter((row) => !row.leaving) })), LEAVE_MS);
    return () => clearTimeout(timer);
  }, [gone, rows]);
  return rows;
}
