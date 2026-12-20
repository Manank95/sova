#!/usr/bin/env node
// WCAG 2.x contrast check for every palette x mode (docs/design/p5-dashboard-plan.md §6.7, §7.4).
// Reads the palette CSS itself, so the numbers checked are the numbers shipped.
//   text, muted, gain, loss, accent : body-size text            -> 4.5 on bg, surface, raised
//   signal, info, fault             : rings, dots, icons, fills -> 3.0 on bg, surface, raised
//   cat-1 .. cat-6                  : graph community fills (M6)  -> 3.0 on bg, surface, raised
//   signal-ink on signal, accent-ink on accent : label on a filled badge or button -> 4.5
import { readdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const dir = join(dirname(fileURLToPath(import.meta.url)), "../src/styles/palettes");
const SURFACES = ["bg", "surface", "raised"];
const TEXT = ["text", "muted", "gain", "loss", "accent"];
const GRAPHIC = ["signal", "info", "fault", "cat-1", "cat-2", "cat-3", "cat-4", "cat-5", "cat-6"];
const ON_FILL = [
  ["signal-ink", "signal"],
  ["accent-ink", "accent"],
];

function luminance(hex) {
  const n = hex.replace("#", "");
  const [r, g, b] = [0, 2, 4].map((i) => {
    const c = parseInt(n.slice(i, i + 2), 16) / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function contrast(a, b) {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

function parsePalette(css) {
  const primitives = new Map();
  for (const m of css.matchAll(/(--[a-z0-9-]+):\s*(#[0-9a-fA-F]{6})\s*;/g)) primitives.set(m[1], m[2]);
  const sets = [];
  const block = /\[data-palette="([a-z]+)"\]\[data-mode="([a-z]+)"\]\s*\{([^}]*)\}/g;
  for (const m of css.matchAll(block)) {
    const tokens = {};
    for (const d of m[3].matchAll(/--sv-([a-z0-9-]+):\s*var\((--[a-z0-9-]+)\)\s*;/g)) {
      const hex = primitives.get(d[2]);
      if (!hex) throw new Error(`${m[1]}/${m[2]}: --sv-${d[1]} points at unknown ${d[2]}`);
      tokens[d[1]] = hex;
    }
    sets.push({ palette: m[1], mode: m[2], tokens });
  }
  return sets;
}

let failures = 0;
let checked = 0;
const rows = [];
function check(set, fg, bg, min) {
  const a = set.tokens[fg];
  const b = set.tokens[bg];
  if (!a || !b) {
    failures += 1;
    rows.push(`FAIL ${set.palette}/${set.mode}: token ${a ? bg : fg} is not defined`);
    return;
  }
  const ratio = contrast(a, b);
  checked += 1;
  const ok = ratio >= min;
  if (!ok) failures += 1;
  if (!ok || process.argv.includes("--all")) {
    rows.push(
      `${ok ? "ok  " : "FAIL"} ${set.palette}/${set.mode}: ${fg} ${a} on ${bg} ${b} = ${ratio.toFixed(2)} (needs ${min})`,
    );
  }
}

const files = readdirSync(dir).filter((f) => f.endsWith(".css")).sort();
const summary = [];
for (const file of files) {
  for (const set of parsePalette(readFileSync(join(dir, file), "utf8"))) {
    const before = failures;
    for (const bg of SURFACES) {
      for (const fg of TEXT) check(set, fg, bg, 4.5);
      for (const fg of GRAPHIC) check(set, fg, bg, 3);
    }
    for (const [fg, bg] of ON_FILL) check(set, fg, bg, 4.5);
    summary.push(`${failures === before ? "pass" : "FAIL"}  ${set.palette} / ${set.mode}`);
  }
}

for (const line of rows) console.log(line);
for (const line of summary) console.log(line);
console.log(`${checked} pairs checked across ${summary.length} palette-mode sets, ${failures} failing`);
process.exit(failures ? 1 : 0);
