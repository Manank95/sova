import { useSyncExternalStore } from "react";

// What a canvas needs from the theme. A canvas cannot read CSS variables, so a token (or a mix
// of tokens) is resolved by the browser once per look and drawn as the colour it came to.

const ATTRIBUTES = ["data-mode", "data-palette", "data-font"];
const current = () => ATTRIBUTES.map((name) => document.documentElement.getAttribute(name) ?? "").join("|");

/** Changes when the look on screen has changed. Read from the document and not from the theme
 * context: the context changes one step before the attributes the colours come from. */
export function useLook(): string {
  return useSyncExternalStore((notify) => {
    const observer = new MutationObserver(notify);
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ATTRIBUTES });
    return () => observer.disconnect();
  }, current);
}

/** Resolves token expressions (`var(--sv-text)`, `color-mix(...)`) to colours, each once. */
export function tokenReader(): (expression: string) => string {
  const known = new Map<string, string>();
  return (expression) => {
    const held = known.get(expression);
    if (held !== undefined) return held;
    const probe = document.createElement("span");
    probe.style.color = expression;
    probe.hidden = true;
    document.body.append(probe);
    const colour = getComputedStyle(probe).color;
    probe.remove();
    known.set(expression, colour);
    return colour;
  };
}

/** The same as `rgb(r, g, b)`, for WebGL code that reads no newer colour syntax. */
export function toRgb(colour: string): string {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 1;
  const ctx = canvas.getContext("2d");
  if (!ctx) return colour;
  ctx.fillStyle = colour;
  ctx.fillRect(0, 0, 1, 1);
  const [r, g, b] = ctx.getImageData(0, 0, 1, 1).data;
  return `rgb(${r}, ${g}, ${b})`;
}
