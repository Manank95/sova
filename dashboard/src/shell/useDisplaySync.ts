import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { saveDisplay } from "../api/ops";
import { keys } from "../api/queries";
import type { Me } from "../api/types";
import { useTheme } from "../theme/ThemeProvider";
import { sanitizeTheme } from "../theme/theme";
import { useToast } from "../ui";

/** A choice is sent this long after the last one, so stepping through palettes is one save. */
export const DISPLAY_SAVE_DELAY_MS = 400;

/** Beside the cached look: the id of the person whose choice in this browser the server does
 * not hold yet. Set when a choice is made, removed when the server has stored it. */
export const DISPLAY_UNSAVED_KEY = "sova_display_unsaved";

function unsavedFor(): string | null {
  try {
    return localStorage.getItem(DISPLAY_UNSAVED_KEY);
  } catch {
    return null;
  }
}
function markUnsaved(userId: string | null): void {
  try {
    if (userId) localStorage.setItem(DISPLAY_UNSAVED_KEY, userId);
    else localStorage.removeItem(DISPLAY_UNSAVED_KEY);
  } catch {
    // storage unavailable: the choice is retried only while this page stays open
  }
}

/** Why the Display controls are off, or null when they work: an admin previewing someone
 * cannot save (`PUT /me/display` answers 403), so nothing is offered that would not stick. */
export function displayLockReason(me: Me): string | null {
  return me.viewing_as ? "Display choices are your own and are not saved while you preview another person. Exit the preview to change them." : null;
}

/**
 * Keeps the Display choice in step with the server (plan §7.4, M7).
 *
 * - The server wins once `/me` has answered: when `Me.display` holds a choice that differs
 *   from the last one seen from the server, it replaces what `localStorage` painted. A person
 *   with nothing saved keeps the browser's choice, and nothing is written for them.
 * - Each choice made on this screen is saved with `PUT /me/display` (all six values), unless
 *   someone is being previewed. Until the server has stored it the choice is marked unsaved
 *   beside the cache; a marked choice is newer than the server's, so it is not replaced and
 *   is sent again with the next change and on the next load.
 * - A `/me` read that was under way when a save finished is dropped (it would carry the look
 *   from before the save), and the saved look is written into the cached `/me` instead.
 */
export function useDisplaySync(me: Me): void {
  const { theme, edits, adoptTheme } = useTheme();
  const client = useQueryClient();
  const toast = useToast();
  const preview = Boolean(me.viewing_as);
  const userId = me.user.id;
  const stored = me.display ? JSON.stringify(sanitizeTheme(me.display)) : null;
  const lastStored = useRef<string | null>(null);
  /** The value of `edits` that has been dealt with (sent, or deliberately not sent). */
  const settled = useRef(edits);
  /** The look as it is now, for a save that starts outside a render. */
  const current = useRef(theme);
  current.current = theme;

  const send = useRef<() => void>(() => undefined);
  send.current = () => {
    const sending = current.current;
    saveDisplay(sending).then(
      async (saved) => {
        lastStored.current = JSON.stringify(sanitizeTheme(saved));
        // Nothing newer was chosen while this was on its way: the server now holds the look.
        if (JSON.stringify(current.current) === JSON.stringify(sending)) markUnsaved(null);
        // A `/me` read begun before this save would land with the look from before it.
        await client.cancelQueries({ queryKey: keys.me });
        client.setQueryData<Me>(keys.me, (cached) => (cached ? { ...cached, display: saved } : cached));
      },
      (error: unknown) =>
        toast(`This display choice is kept in this browser only for now: the server did not save it (${error instanceof Error ? error.message : String(error)}). It is sent again with your next change, or the next time Sova loads in this browser.`),
    );
  };

  // The server's copy replaces the cache, unless this browser holds a choice of this person
  // that the server has not stored: then that choice is sent instead (once per load).
  const retried = useRef(false);
  useEffect(() => {
    if (!preview && unsavedFor() === userId) {
      if (stored !== null) lastStored.current = stored;
      if (!retried.current && settled.current === edits) {
        retried.current = true;
        send.current();
      }
      return;
    }
    if (stored === null || stored === lastStored.current) return;
    lastStored.current = stored;
    // A choice made here and not sent yet is newer than this answer; its save follows.
    if (settled.current !== edits) return;
    adoptTheme(sanitizeTheme(JSON.parse(stored)));
  }, [stored, edits, adoptTheme, preview, userId]);

  useEffect(() => {
    if (edits === settled.current) return;
    if (preview) {
      settled.current = edits;
      return;
    }
    markUnsaved(userId);
    const timer = setTimeout(() => {
      settled.current = edits;
      send.current();
    }, DISPLAY_SAVE_DELAY_MS);
    return () => clearTimeout(timer);
  }, [edits, preview, userId]);
}
