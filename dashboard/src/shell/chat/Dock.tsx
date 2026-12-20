import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { useMediaQuery } from "../../lib/useMediaQuery";
import { IconButton } from "../../ui";
import { DOCKED, MODAL_CHAT, useChatUi } from "./ChatUi";
import { Conversation } from "./Conversation";
import { SessionControls } from "./SessionControls";

const WIDTH_KEY = "sova_chat_width";
const MIN_WIDTH = 320;
const MAX_WIDTH = 560;
/** The page beside a docked chat keeps at least this much room. */
const PAGE_MIN = 900;
/** The labelled rail beside the page from 1440 px (`--spacing-rail`, styles/theme.css). */
const RAIL = 176;

/** The widest the docked chat may be at this window width: the rail and 900 px of page come
 * first. From 1440 px the narrowest dock always leaves that (1440 - 176 - 320 = 944), so the
 * dock is beside the page exactly where the layout puts it there; below 1440 it is an overlay. */
const widest = () => Math.max(MIN_WIDTH, Math.min(MAX_WIDTH, window.innerWidth - RAIL - PAGE_MIN));
const clamp = (width: number) => Math.round(Math.min(Math.max(width, MIN_WIDTH), widest()));

function storedWidth(): number {
  const saved = Number(localStorage.getItem(WIDTH_KEY));
  return clamp(Number.isFinite(saved) && saved > 0 ? saved : MIN_WIDTH);
}

/**
 * The chat dock. Beside the page from 1440 px, where its left edge drags (or takes the arrow
 * keys) to resize and the width is remembered; an overlay panel from 1024 px; below that it
 * covers the screen as a modal dialog: the shell behind it is inert (`shell/Shell`), focus
 * stays inside, Escape or Close leaves it. It stays mounted while closed, so a draft and the
 * scroll position are kept; the conversation itself lives in the chat store and keeps
 * arriving either way.
 */
export default function ChatDock() {
  const { open, setOpen } = useChatUi();
  const docked = useMediaQuery(DOCKED);
  const modal = useMediaQuery(MODAL_CHAT);
  const [width, setWidth] = useState(storedWidth);
  const dragging = useRef(false);
  const panel = useRef<HTMLElement>(null);

  // A narrower window narrows the dock too, so the page keeps its room; the remembered width
  // is not changed by that.
  useEffect(() => {
    const onResize = () => setWidth(clamp(Number(localStorage.getItem(WIDTH_KEY)) || MIN_WIDTH));
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  const resize = (next: number) => {
    const value = clamp(next);
    setWidth(value);
    localStorage.setItem(WIDTH_KEY, String(value));
  };
  const onPointerDown = (event: PointerEvent<HTMLDivElement>) => {
    dragging.current = true;
    event.currentTarget.setPointerCapture(event.pointerId);
  };
  const onPointerMove = (event: PointerEvent<HTMLDivElement>) => dragging.current && resize(window.innerWidth - event.clientX);
  const onPointerUp = () => (dragging.current = false);
  const onHandleKey = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "ArrowLeft") resize(width + 16);
    else if (event.key === "ArrowRight") resize(width - 16);
    else return;
    event.preventDefault();
  };

  // Opening moves focus into the dock (the message field).
  useEffect(() => {
    if (open) panel.current?.querySelector<HTMLElement>("textarea")?.focus();
  }, [open]);

  return (
    <aside
      ref={panel}
      aria-label="Chat"
      role={modal ? "dialog" : undefined}
      aria-modal={modal ? true : undefined}
      hidden={!open}
      style={docked ? { width } : undefined}
      onKeyDown={(event) => {
        // Escape closes a dock that covers the page; a docked one is part of the layout.
        // Keys from a menu or dialog opened here arrive too (React portals); only the dock's own count.
        if (event.key === "Escape" && !docked && panel.current?.contains(event.target as Node)) setOpen(false);
      }}
      className="fixed inset-0 z-30 flex flex-col bg-surface shadow-overlay lg:absolute lg:left-auto lg:w-[min(26rem,calc(100vw-4rem))] lg:border-l lg:border-line xl:relative xl:inset-auto xl:z-auto xl:shrink-0 xl:shadow-none"
    >
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label="Chat width"
        aria-valuenow={width}
        aria-valuemin={MIN_WIDTH}
        aria-valuemax={widest()}
        tabIndex={0}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onKeyDown={onHandleKey}
        className="absolute inset-y-0 -left-1 z-10 hidden w-2 cursor-col-resize hover:bg-line focus-visible:bg-accent xl:block"
      />
      <header className="flex min-h-row items-center gap-1 border-b border-line py-1 pr-1 pl-pad">
        <h2 className="m-0 shrink-0 text-ui font-semibold">Chat</h2>
        <SessionControls onLeave={() => !docked && setOpen(false)} />
        <IconButton icon="close" label="Close chat" onClick={() => setOpen(false)} />
      </header>
      <Conversation shown={open} onNavigate={(target) => !docked && target.type !== "chain" && setOpen(false)} />
    </aside>
  );
}
