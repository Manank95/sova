// The theme sets a viewer can choose (plan §7.4). Each value selects one CSS block through a
// root attribute; adding a set is one CSS block or palette file plus one entry here.

export interface Choice<T extends string> {
  value: T;
  label: string;
  note: string;
}

export const MODES = [
  { value: "night", label: "Night", note: "Dark, the default" },
  { value: "day", label: "Day", note: "Light" },
] as const satisfies readonly Choice<string>[];

export const PALETTES = [
  { value: "sova", label: "Sova", note: "Blue-black ink" },
  { value: "geist", label: "Geist", note: "Neutral greys, blue data" },
  { value: "once", label: "Once", note: "Violet-tinted, violet data" },
  { value: "carbon", label: "Carbon", note: "Black and white only" },
  { value: "stone", label: "Stone", note: "Warm greys, paper by day" },
] as const satisfies readonly Choice<string>[];

export const FONTS = [
  { value: "plex", label: "Plex", note: "IBM Plex Sans, a serif for reports" },
  { value: "geist", label: "Geist", note: "Geist Sans" },
  { value: "system", label: "System", note: "Your device's own fonts" },
] as const satisfies readonly Choice<string>[];

export const RADII = [
  { value: "sharp", label: "Sharp", note: "Square, no curve" },
  { value: "soft", label: "Soft", note: "A slight curve" },
] as const satisfies readonly Choice<string>[];

export const DENSITIES = [
  { value: "comfortable", label: "Comfortable", note: "More room per row" },
  { value: "compact", label: "Compact", note: "More rows on screen" },
  { value: "tight", label: "Tight", note: "The most on screen, smaller figures" },
] as const satisfies readonly Choice<string>[];

/** The news ticker was removed (the Desk has a news tile). The server still keeps the value with
 * the others and wants all six, so it is always sent as "off". */
export const TICKERS = [{ value: "off", label: "Off", note: "" }] as const satisfies readonly Choice<string>[];

export interface Theme {
  mode: (typeof MODES)[number]["value"];
  palette: (typeof PALETTES)[number]["value"];
  font: (typeof FONTS)[number]["value"];
  radius: (typeof RADII)[number]["value"];
  density: (typeof DENSITIES)[number]["value"];
  ticker: (typeof TICKERS)[number]["value"];
}

export const DEFAULT_THEME: Theme = {
  mode: "night",
  palette: "geist",
  font: "plex",
  radius: "sharp",
  density: "comfortable",
  ticker: "off",
};

export const THEME_AXES = {
  mode: MODES,
  palette: PALETTES,
  font: FONTS,
  radius: RADII,
  density: DENSITIES,
  ticker: TICKERS,
} as const satisfies Record<keyof Theme, readonly Choice<string>[]>;
