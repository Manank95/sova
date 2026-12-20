import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { ensureFontSet } from "./fonts";
import { DEFAULT_THEME, type Theme } from "./sets";
import { applyTheme, loadTheme, saveTheme } from "./theme";

interface ThemeContextValue {
  theme: Theme;
  /** A choice the person at the screen made. Applied at once and counted in `edits`. */
  setTheme: (patch: Partial<Theme>) => void;
  /** Back to the defaults; also the person's own choice. */
  resetTheme: () => void;
  /** Takes the choice the server stores for this person. Not counted as an edit, so it is
   * not sent back to the server. */
  adoptTheme: (theme: Theme) => void;
  /** How many choices were made on this screen since it loaded; the shell saves on each
   * (`shell/useDisplaySync`). */
  edits: number;
}

const ThemeContext = createContext<ThemeContextValue | null>(null);

interface ThemeState {
  theme: Theme;
  edits: number;
}

/**
 * The Display choice (plan §7.4). It starts from `localStorage`, which the inline script in
 * index.html has already applied before first paint, and is written back there on every
 * change, so the next load paints the same look without waiting for the server. The server's
 * copy (`Me.display`) replaces it once `/me` has answered; that is the shell's job, because
 * only the shell knows who is signed in.
 */
export function ThemeProvider({ children }: { children: ReactNode }) {
  const [{ theme, edits }, setState] = useState<ThemeState>(() => ({ theme: loadTheme(), edits: 0 }));

  useEffect(() => {
    applyTheme(theme);
    ensureFontSet(theme.font);
    saveTheme(theme);
  }, [theme]);

  const setTheme = useCallback((patch: Partial<Theme>) => setState((state) => ({ theme: { ...state.theme, ...patch }, edits: state.edits + 1 })), []);
  const resetTheme = useCallback(() => setState((state) => ({ theme: DEFAULT_THEME, edits: state.edits + 1 })), []);
  const adoptTheme = useCallback((next: Theme) => setState((state) => ({ theme: next, edits: state.edits })), []);
  const value = useMemo(() => ({ theme, setTheme, resetTheme, adoptTheme, edits }), [theme, setTheme, resetTheme, adoptTheme, edits]);

  return <ThemeContext value={value}>{children}</ThemeContext>;
}

export function useTheme(): ThemeContextValue {
  const value = useContext(ThemeContext);
  if (!value) throw new Error("useTheme needs a ThemeProvider above it");
  return value;
}
