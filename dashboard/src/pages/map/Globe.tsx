import { useEffect, useMemo, useRef, useState } from "react";
import { useReducedMotion } from "../../lib/useMediaQuery";
import { cx, EmptyState, IconButton } from "../../ui";
import type { GlobeArc } from "./arcs";
import { countryPlaces, middleOf, type LonLat } from "./geo";
import { GlobeView } from "./globe";
import { useLook } from "./look";

export interface GlobeProps {
  /** numeric code -> fill (a token expression). Countries not listed are drawn as no data. */
  fills: ReadonlyMap<string, string>;
  /** numeric code -> the line shown under the pointer. */
  titles: ReadonlyMap<string, string>;
  /** numeric code of the selected country. */
  selected?: string;
  onSelect: (numeric: string | undefined) => void;
  labels: readonly { numeric: string; text: string }[];
  arcs: readonly GlobeArc[];
  /** Turn to the middle of these countries, once per `key` (a theme's own part of the world). */
  frame?: { key: string; numerics: readonly string[] };
  label: string;
  className?: string;
}

const CONTROL = "border border-line bg-surface";

/**
 * The globe on the page: it hands what to draw to `GlobeView` and holds the buttons. Nothing
 * here renders per frame. The canvas is for pointers; the ranked list beside it and the table
 * select the same countries from the keyboard.
 */
export function Globe({ fills, titles, selected, onSelect, labels, arcs, frame, label, className }: GlobeProps) {
  const land = useRef<HTMLCanvasElement>(null);
  const over = useRef<HTMLCanvasElement>(null);
  const readout = useRef<HTMLDivElement>(null);
  const hint = useRef<HTMLDivElement>(null);
  const view = useRef<GlobeView | null>(null);
  const [failed, setFailed] = useState(false);
  const [moving, setMoving] = useState(false);
  const reduced = useReducedMotion();
  const look = useLook();
  const select = useRef(onSelect);
  select.current = onSelect;

  useEffect(() => {
    if (!land.current || !over.current) return;
    let hide: ReturnType<typeof setTimeout> | undefined;
    try {
      view.current = new GlobeView(land.current, over.current, {
        onSelect: (numeric) => select.current(numeric),
        onMotion: setMoving,
        onHover: (text, x, y) => {
          const box = readout.current;
          if (!box) return;
          box.hidden = text === null;
          if (text === null) return;
          box.textContent = text;
          // Beside the pointer, on the side with more room.
          const room = box.parentElement!.clientWidth;
          box.style.transform = `translate(${x > room / 2 ? `calc(${x - 14}px - 100%)` : `${x + 14}px`}, ${Math.max(4, y - 34)}px)`;
        },
        onWheelIgnored: () => {
          if (!hint.current) return;
          hint.current.style.opacity = "1";
          clearTimeout(hide);
          hide = setTimeout(() => hint.current && (hint.current.style.opacity = "0"), 1400);
        },
      });
    } catch {
      setFailed(true);
    }
    return () => {
      clearTimeout(hide);
      view.current?.destroy();
      view.current = null;
    };
  }, []);

  useEffect(() => view.current?.setReduced(reduced), [reduced]);
  const drawnLook = useRef(look);
  useEffect(() => {
    if (drawnLook.current === look) return;
    drawnLook.current = look;
    view.current?.refreshLook();
  }, [look]);
  useEffect(() => view.current?.setScene({ fills, titles, selected, labels, arcs }), [fills, titles, selected, labels, arcs]);

  // A country in the address when the page opens is where the globe starts.
  const opened = useRef(false);
  useEffect(() => {
    if (selected) view.current?.show(selected, opened.current);
    opened.current = true;
  }, [selected]);
  const middle = useMemo((): LonLat | null => {
    const wanted = new Set(frame?.numerics);
    return middleOf(countryPlaces().filter((place) => place.shape.numeric && wanted.has(place.shape.numeric)).map((place) => place.anchor));
  }, [frame]);
  const framed = useRef<string | undefined>(undefined);
  useEffect(() => {
    if (!frame || framed.current === frame.key) return;
    framed.current = frame.key;
    if (middle && !selected) view.current?.show(middle);
  }, [frame, middle, selected]);

  if (failed) {
    return (
      <EmptyState icon="info" title="This browser cannot draw the globe">
        The list beside it and the table have the same countries.
      </EmptyState>
    );
  }
  return (
    <div className={cx("relative overflow-hidden", className)}>
      <div role="img" aria-label={label} className="absolute inset-0">
        <canvas ref={land} className="absolute inset-0 size-full" />
        {/* Up and down on a touch screen scrolls the page; sideways and two fingers move the globe. */}
        <canvas ref={over} className="absolute inset-0 size-full cursor-grab touch-pan-y" />
      </div>
      <div ref={readout} hidden aria-hidden="true" className="pointer-events-none absolute top-0 left-0 z-10 max-w-72 rounded-control border border-line bg-surface px-2.5 py-1.5 text-data text-text shadow-overlay" />
      <div ref={hint} aria-hidden="true" style={{ opacity: 0 }} className="pointer-events-none absolute inset-x-0 bottom-4 mx-auto w-fit rounded-control border border-line bg-surface px-2.5 py-1.5 text-data text-text transition-opacity duration-200">
        Hold Ctrl or Command and scroll to zoom
      </div>
      <div role="group" aria-label="Globe controls" className="absolute right-3 bottom-3 flex flex-col gap-1.5 print:hidden">
        {!reduced && <IconButton icon={moving ? "pause" : "play"} label={moving ? "Stop the motion" : "Turn the globe"} className={CONTROL} onClick={() => view.current?.setPlaying(!moving)} />}
        <IconButton icon="locate" label="Back to the first view" className={CONTROL} onClick={() => view.current?.home(middle ?? undefined)} />
        <IconButton icon="plus" label="Zoom in" className={CONTROL} onClick={() => view.current?.zoomBy(1.5)} />
        <IconButton icon="minus" label="Zoom out" className={CONTROL} onClick={() => view.current?.zoomBy(1 / 1.5)} />
      </div>
    </div>
  );
}
