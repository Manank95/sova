// The theme sets a viewer can choose (plan §7.4). Each value selects one CSS block through a
// root attribute; adding a set is one CSS block or palette file plus one entry here.

export interface Choice<T extends string> {
  value: T;
  label: string;
  note: string;
}

export const MODES = [
  { value: "night", label: "Night", note: "Dark desk, the default" },
  { value: "day", label: "Day", note: "Light variant of the same palette" },
] as const satisfies readonly Choice<string>[];

export const PALETTES = [
  { value: "sova", label: "Sova", note: "Blue-black ink with one amber signal" },
  { value: "geist", label: "Geist", note: "Neutral greys with a blue accent" },
  { value: "once", label: "Once", note: "Violet-tinted neutrals, violet and cyan" },
] as const satisfies readonly Choice<string>[];

export const FONTS = [
  { value: "plex", label: "Plex", note: "IBM Plex Sans, Condensed in tables, Source Serif 4 in reports" },
  { value: "geist", label: "Geist", note: "Geist Sans and Geist Mono, downloaded when chosen" },
  { value: "system", label: "System", note: "Your device's own fonts, nothing downloaded" },
] as const satisfies readonly Choice<string>[];

export const RADII = [
  { value: "sharp", label: "Sharp", note: "2 / 4 / 6 px" },
  { value: "soft", label: "Soft", note: "4 / 8 / 12 px" },
  { value: "round", label: "Round", note: "8 / 12 / 20 px" },
] as const satisfies readonly Choice<string>[];

export const DENSITIES = [
  { value: "compact", label: "Compact", note: "28 px rows" },
  { value: "comfortable", label: "Comfortable", note: "36 px rows" },
] as const satisfies readonly Choice<string>[];

export interface Theme {
  mode: (typeof MODES)[number]["value"];
  palette: (typeof PALETTES)[number]["value"];
  font: (typeof FONTS)[number]["value"];
  radius: (typeof RADII)[number]["value"];
  density: (typeof DENSITIES)[number]["value"];
}

export const DEFAULT_THEME: Theme = {
  mode: "night",
  palette: "sova",
  font: "plex",
  radius: "sharp",
  density: "compact",
};

export const THEME_AXES = {
  mode: MODES,
  palette: PALETTES,
  font: FONTS,
  radius: RADII,
  density: DENSITIES,
} as const satisfies Record<keyof Theme, readonly Choice<string>[]>;
