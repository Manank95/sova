import type { Theme } from "./sets";

let geist: Promise<unknown> | null = null;

/** Fetches the files of an alternative font set the first time it is chosen. */
export function ensureFontSet(font: Theme["font"]): void {
  if (font === "geist") geist ??= import("../styles/fonts-geist.css");
}
