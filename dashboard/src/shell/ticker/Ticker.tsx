import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { tickerQuery } from "../../api/intel";
import type { TickerItem } from "../../api/types";
import { useMediaQuery } from "../../lib/useMediaQuery";
import { formatStamp } from "../../lib/format";
import { cx, Icon, IconButton, InjectionFlag, Untrusted } from "../../ui";
import { useChainParam } from "../audit/chainRef";

const REDUCED_MOTION = "(prefers-reduced-motion: reduce)";
/** Pixels per second: a headline crosses a 1440 px strip in about half a minute. */
const SPEED = 48;

interface ItemProps {
  item: TickerItem;
  onOpen: (id: string) => void;
  /** The repeated copy that makes the loop seamless: clickable, but not a tab stop. */
  copy?: boolean;
  className?: string;
}

/** One headline: importance, the title as text, its theme and symbols. Opens the event. */
function Item({ item, onOpen, copy = false, className }: ItemProps) {
  return (
    <button
      type="button"
      tabIndex={copy ? -1 : undefined}
      onClick={() => onOpen(item.id)}
      // A headline reached with Tab may be outside the strip: bring it in.
      onFocus={(event) => event.currentTarget.scrollIntoView?.({ inline: "nearest", block: "nearest" })}
      title={item.title}
      className={cx("inline-flex h-full min-w-0 shrink-0 items-center gap-2 px-3 text-ui whitespace-nowrap hover:bg-raised", className)}
    >
      <span className="font-data text-data text-muted">
        <span className="sr-only">importance </span>
        {item.importance.toFixed(2)}
      </span>
      {item.needs_human_review && <InjectionFlag />}
      {/* A fetched headline: text only, cut with an ellipsis when very long. */}
      <Untrusted className="max-w-[44rem] min-w-0 truncate">{item.title}</Untrusted>
      {item.theme && <Untrusted className="max-w-48 truncate rounded-cell border border-line px-1.5 font-data text-data">{item.theme.title}</Untrusted>}
      {item.symbols.length > 0 && <span className="font-data text-data text-muted">{item.symbols.slice(0, 3).join(" ")}</span>}
    </button>
  );
}

/** True while the tab is in the background. */
function useHidden(): boolean {
  const [hidden, setHidden] = useState(() => document.hidden);
  useEffect(() => {
    const update = () => setHidden(document.hidden);
    document.addEventListener("visibilitychange", update);
    return () => document.removeEventListener("visibilitychange", update);
  }, []);
  return hidden;
}

/** `:focus-visible`: focus the keyboard put there, not focus handed back after a click. */
function focusedByKeyboard(target: Element): boolean {
  try {
    return target.matches(":focus-visible");
  } catch {
    return false; // an engine without the selector: do not hold
  }
}

/**
 * The moving strip. When one copy of the list is at least as wide as the strip, a second copy
 * follows it and the pair is scrolled left at a steady pace, wrapping at the half-way point;
 * with fewer headlines than that there is one copy and nothing moves. It is a real scroll
 * container, so a headline reached with Tab is brought into view. The frame loop exists only
 * while the strip is moving: not while paused, hovered, focused from the keyboard, or in a
 * background tab. It is `relative` so that the visually hidden labels inside are clipped with
 * it; otherwise they sit thousands of pixels to the right and the document scrolls sideways.
 */
function Marquee({ items, paused, onOpen }: { items: readonly TickerItem[]; paused: boolean; onOpen: (id: string) => void }) {
  const strip = useRef<HTMLDivElement>(null);
  const first = useRef<HTMLDivElement>(null);
  const [loops, setLoops] = useState(true);
  const [hovered, setHovered] = useState(false);
  const [focused, setFocused] = useState(false);
  const hidden = useHidden();

  useEffect(() => {
    const element = strip.current;
    const copy = first.current;
    if (!element || !copy) return;
    const measure = () => setLoops(copy.offsetWidth >= element.clientWidth);
    measure();
    if (typeof ResizeObserver !== "function") return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    observer.observe(copy);
    return () => observer.disconnect();
  }, [items]);

  const moving = loops && !paused && !hovered && !focused && !hidden;
  useEffect(() => {
    const element = strip.current;
    if (!element || !moving || typeof requestAnimationFrame !== "function") return;
    let frame = 0;
    let last = performance.now();
    let position = element.scrollLeft;
    const step = (now: number) => {
      const elapsed = Math.min(100, now - last);
      last = now;
      const half = element.scrollWidth / 2;
      if (half > 0) {
        position = (position + (elapsed * SPEED) / 1000) % half;
        element.scrollLeft = position;
      }
      frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [moving, items]);

  return (
    <div
      ref={strip}
      data-ticker={loops ? "moving" : "short"}
      data-moving={moving}
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
      onFocus={(event) => setFocused(focusedByKeyboard(event.target))}
      onBlur={() => setFocused(false)}
      className="relative flex h-full min-w-0 flex-1 overflow-hidden"
    >
      <div ref={first} className="flex h-full shrink-0 divide-x divide-line">
        {items.map((item) => (
          <Item key={item.id} item={item} onOpen={onOpen} />
        ))}
      </div>
      {loops && (
        <div aria-hidden="true" className="flex h-full shrink-0 divide-x divide-line border-l border-line">
          {items.map((item) => (
            <Item key={item.id} item={item} onOpen={onOpen} copy />
          ))}
        </div>
      )}
    </div>
  );
}

/** With reduced motion nothing moves: the latest headline, and buttons to step through the rest. */
function Stepper({ items, onOpen }: { items: readonly TickerItem[]; onOpen: (id: string) => void }) {
  const [index, setIndex] = useState(0);
  const at = Math.min(index, items.length - 1);
  const item = items[at]!;
  return (
    <div data-ticker="still" className="flex h-full min-w-0 flex-1 items-center">
      <IconButton icon="chevronLeft" label="Newer headline" disabled={at === 0} onClick={() => setIndex(at - 1)} className="size-8 disabled:opacity-40" />
      <IconButton icon="chevronRight" label="Older headline" disabled={at === items.length - 1} onClick={() => setIndex(at + 1)} className="size-8 disabled:opacity-40" />
      <span className="px-1 font-data text-data whitespace-nowrap text-muted">
        {at + 1} of {items.length}
      </span>
      <Item item={item} onOpen={onOpen} className="shrink" />
    </div>
  );
}

/**
 * The news ticker along the bottom of the shell (plan §6): the latest triaged events at or
 * above the ticker floor, newest first, refreshed by the `news` topic. One line. The button
 * pauses it and always says which state it is in; hovering or keyboard focus only holds it
 * for as long as they last, so it moves again after an event opened from it is closed. A
 * click opens the event in the drawer. Its own chunk, loaded after the shell.
 */
export default function Ticker() {
  const chain = useChainParam();
  const reduced = useMediaQuery(REDUCED_MOTION);
  const [paused, setPaused] = useState(false);
  const { data, isError } = useQuery(tickerQuery);
  const items = data?.items ?? [];
  const open = (id: string) => chain.open("event", id);
  return (
    <section aria-label="News ticker" className="flex h-full items-center">
      {data?.delayed_until && (
        <span role="note" title={`Your plan shows the ticker as it stood on ${formatStamp(data.delayed_until)}. Newer headlines are left out.`} className="inline-flex h-full shrink-0 items-center gap-1 border-r border-line px-2 text-data whitespace-nowrap text-muted">
          <Icon name="clock" size={14} className="text-info" />
          as of {formatStamp(data.delayed_until)}
        </span>
      )}
      {!reduced && items.length > 0 && (
        <IconButton icon={paused ? "play" : "pause"} label={paused ? "Resume the ticker" : "Pause the ticker"} aria-pressed={paused} onClick={() => setPaused((on) => !on)} className="size-8 border-r border-line" />
      )}
      {isError && <p className="m-0 px-3 text-data text-muted">The ticker did not load. The news stream under Intelligence has the same events.</p>}
      {data && items.length === 0 && <p className="m-0 px-3 text-data text-muted">No triaged event at importance {data.floor.toFixed(2)} or above yet.</p>}
      {items.length > 0 && (reduced ? <Stepper items={items} onOpen={open} /> : <Marquee items={items} paused={paused} onOpen={open} />)}
    </section>
  );
}
