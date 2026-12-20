import { DEFAULT_THEME, THEME_AXES, type Theme } from "./sets";

// The stored choice is applied twice: by the inline script in index.html before first paint
// (so there is no flash), and by `applyTheme` whenever it changes. Keep the storage key and the
// attribute names in step with that script.
export const THEME_STORAGE_KEY = "sova_display";

const AXES = Object.keys(THEME_AXES) as (keyof Theme)[];

function isChoice(axis: keyof Theme, value: unknown): boolean {
  return THEME_AXES[axis].some((choice) => choice.value === value);
}

/** Keeps known values and fills the rest from the defaults; never throws on bad storage. */
export function sanitizeTheme(input: unknown): Theme {
  const source = input && typeof input === "object" ? (input as Record<string, unknown>) : {};
  const theme: Record<string, string> = { ...DEFAULT_THEME };
  for (const axis of AXES) {
    const value = source[axis];
    if (typeof value === "string" && isChoice(axis, value)) theme[axis] = value;
  }
  return theme as unknown as Theme;
}

export function loadTheme(): Theme {
  try {
    return sanitizeTheme(JSON.parse(localStorage.getItem(THEME_STORAGE_KEY) ?? "null"));
  } catch {
    return DEFAULT_THEME;
  }
}

export function saveTheme(theme: Theme): void {
  try {
    localStorage.setItem(THEME_STORAGE_KEY, JSON.stringify(theme));
  } catch {
    // storage unavailable (private mode): the choice lasts for this page only
  }
}

/** Writes one data-* attribute per axis; the look axes select the token sets. */
export function applyTheme(theme: Theme, root: HTMLElement = document.documentElement): void {
  for (const axis of AXES) root.setAttribute(`data-${axis}`, theme[axis]);
}
