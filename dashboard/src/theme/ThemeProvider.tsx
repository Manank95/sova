import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { ensureFontSet } from "./fonts";
import { DEFAULT_THEME, type Theme } from "./sets";
import { applyTheme, loadTheme, saveTheme } from "./theme";

interface ThemeContextValue {
  theme: Theme;
  setTheme: (patch: Partial<Theme>) => void;
  resetTheme: () => void;
}

const ThemeContext = createContext<ThemeContextValue | null>(null);

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [theme, setState] = useState<Theme>(loadTheme);

  useEffect(() => {
    applyTheme(theme);
    ensureFontSet(theme.font);
    saveTheme(theme);
  }, [theme]);

  const setTheme = useCallback((patch: Partial<Theme>) => setState((t) => ({ ...t, ...patch })), []);
  const resetTheme = useCallback(() => setState(DEFAULT_THEME), []);
  const value = useMemo(() => ({ theme, setTheme, resetTheme }), [theme, setTheme, resetTheme]);

  return <ThemeContext value={value}>{children}</ThemeContext>;
}

export function useTheme(): ThemeContextValue {
  const value = useContext(ThemeContext);
  if (!value) throw new Error("useTheme needs a ThemeProvider above it");
  return value;
}
