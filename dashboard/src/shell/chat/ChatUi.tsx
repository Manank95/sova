import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type { ChatContextRef, Me } from "../../api/types";
import { useMediaQuery } from "../../lib/useMediaQuery";
import { useStable } from "../../lib/useStable";
import { useChainParam } from "../audit/chainRef";
import { Button, focusAfterDialog, focusPage } from "../../ui";
import { chatEnabled } from "../nav";

interface ChatUi {
  /** The plan includes chat and nobody is being previewed. False: no chat control exists. */
  available: boolean;
  open: boolean;
  /** True once the dock has been opened: its chunk is loaded and it stays mounted. */
  mounted: boolean;
  setOpen: (open: boolean) => void;
  toggle: () => void;
  /** Rows an "Ask about this" button pinned to the next message's context. */
  pinned: readonly ChatContextRef[];
  /** Opens the dock with these rows pinned. Nothing is sent. */
  ask: (refs: readonly ChatContextRef[]) => void;
  clearPinned: () => void;
  /** Counts the asks, so the composer can take focus on each one. */
  asked: number;
}

const ChatUiContext = createContext<ChatUi | null>(null);

export function useChatUi(): ChatUi {
  const ui = useContext(ChatUiContext);
  if (!ui) throw new Error("useChatUi is only available inside the shell");
  return ui;
}

const DOCK = 'aside[aria-label="Chat"]';
const composer = () => document.querySelector<HTMLElement>(`${DOCK} textarea`);

/**
 * Whether the dock is open and which rows are pinned. The conversation itself lives in the
 * chat store, in the dock's own chunk. Ctrl/Cmd + . opens and closes the dock; with the audit
 * drawer open it asks about the drawer's row instead. Closing the dock gives focus back to
 * whatever had it when the dock opened.
 */
export function ChatUiProvider({ me, children }: { me: Me; children: ReactNode }) {
  const available = chatEnabled(me);
  const chain = useChainParam();
  const [open, setOpenState] = useState(false);
  const [mounted, setMounted] = useState(false);
  const [pinned, setPinned] = useState<readonly ChatContextRef[]>([]);
  const [asked, setAsked] = useState(0);
  const opener = useRef<HTMLElement | null>(null);

  const setOpen = useCallback(
    (next: boolean) => {
      if (!available) return;
      const active = document.activeElement;
      if (next && active instanceof HTMLElement && active !== document.body && !active.closest(DOCK)) opener.current = active;
      setOpenState(next);
      if (next) setMounted(true);
    },
    [available],
  );
  const toggle = useCallback(() => setOpen(!open), [open, setOpen]);
  const ask = useCallback(
    (refs: readonly ChatContextRef[]) => {
      if (!available) return;
      setPinned(refs);
      setAsked((count) => count + 1);
      setOpen(true);
      // A dialog open over the page holds focus until it closes; then the composer takes it.
      if (document.querySelector('[role="dialog"]')) focusAfterDialog(composer);
    },
    [available, setOpen],
  );
  const clearPinned = useCallback(() => setPinned([]), []);

  // Focus back where it was once the dock closes, if it was inside the dock (now hidden).
  const wasOpen = useRef(false);
  useEffect(() => {
    if (wasOpen.current && !open) {
      const active = document.activeElement;
      if (!active || active === document.body || active.closest(DOCK)) {
        if (opener.current?.isConnected) opener.current.focus();
        else focusPage();
      }
    }
    wasOpen.current = open;
  }, [open]);

  const onKey = useStable((event: KeyboardEvent) => {
    if (!(event.metaKey || event.ctrlKey) || event.key !== ".") return;
    event.preventDefault();
    const row = chain.current;
    if (row) {
      // The drawer covers the page: its row goes with the question and the drawer closes.
      ask([row]);
      chain.close();
    } else toggle();
  });
  useEffect(() => {
    if (!available) return;
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [available, onKey]);

  const value = useMemo(
    () => ({ available, open: available && open, mounted: available && mounted, setOpen, toggle, pinned, ask, clearPinned, asked }),
    [available, open, mounted, setOpen, toggle, pinned, ask, clearPinned, asked],
  );
  return <ChatUiContext value={value}>{children}</ChatUiContext>;
}

/** From here the dock sits beside the page instead of over it (plan §6.7). */
export const DOCKED = "(min-width: 1440px)";

/** Below this the open dock covers the whole screen and is a modal dialog (plan §6.7, M7). */
export const MODAL_CHAT = "(max-width: 1023px)";

/** True while the dock is open beside the page and takes its width: a page with a wide
 * layout lays itself out on what is left. */
export function useDockedChat(): boolean {
  const ui = useChatUi();
  return useMediaQuery(DOCKED) && ui.open;
}

/** "Ask about this": opens the chat with the row pinned as context. Renders nothing for a
 * viewer without chat. */
export function AskButton({ refs, className }: { refs: readonly ChatContextRef[]; className?: string }) {
  const chat = useChatUi();
  if (!chat.available) return null;
  return (
    <Button variant="ghost" icon="chat" className={className} onClick={() => chat.ask(refs)}>
      Ask about this
    </Button>
  );
}
