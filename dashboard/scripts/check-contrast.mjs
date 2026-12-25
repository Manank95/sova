#!/usr/bin/env node
// WCAG 2.x contrast check for every palette x mode (docs/design/p5-dashboard-plan.md §6.7, §7.4).
// Reads the palette CSS itself, so the numbers checked are the numbers shipped.
//   text, muted, gain, loss, accent : body-size text            -> 4.5 on bg, surface, raised
//   signal, info, fault             : rings, dots, icons, fills -> 3.0 on bg, surface, raised
//   cat-1 .. cat-6                  : graph community fills (M6)  -> 3.0 on bg, surface, raised
//   signal-ink on signal, accent-ink on accent : label on a filled badge or button -> 4.5
//   cat-1 .. cat-6 against each other             : told apart (see SEPARATION below)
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

// ---- separation of the six categorical colours (M6). A community is told from another by
// colour alone on the canvas, so every pair must stay apart for normal colour vision and for
// the two common dichromacies. Distance is Euclidean in OKLab (Ottosson 2020), where about
// 0.02 is a just-noticeable difference between large patches. The marks are small (nodes of
// 5 to 15 px), so the bar is five of those for normal vision (0.10) and four (0.08) under
// simulation: a dichromat's colours lie on a plane, and the 3:1 rule against the surfaces
// already removes half of its lightness range (a search for the best six under these rules
// tops out near 0.18 with neon colours). Simulation: Machado, Oliveira and Fernandes, "A
// Physiologically-based Model for Simulation of Color Vision Deficiency", IEEE TVCG 15(6),
// 2009, the severity 1.0 matrices, applied to linear RGB and clamped to the gamut. The
// matrices are typed from the paper's table, not fetched; each row sums to 1 (white stays
// white), which the script asserts.
const SEPARATION = { normal: 0.1, deutan: 0.08, protan: 0.08 };
const VISION = {
  normal: [
    [1, 0, 0],
    [0, 1, 0],
    [0, 0, 1],
  ],
  protan: [
    [0.152286, 1.052583, -0.204868],
    [0.114503, 0.786281, 0.099216],
    [-0.003882, -0.048116, 1.051998],
  ],
  deutan: [
    [0.367322, 0.860646, -0.227968],
    [0.280085, 0.672501, 0.047413],
    [-0.01182, 0.04294, 0.968881],
  ],
};
for (const [name, matrix] of Object.entries(VISION)) {
  for (const row of matrix) {
    if (Math.abs(row[0] + row[1] + row[2] - 1) > 1e-5) throw new Error(`${name}: a simulation matrix row does not sum to 1`);
  }
}
const CATS = ["cat-1", "cat-2", "cat-3", "cat-4", "cat-5", "cat-6"];

function linearRgb(hex) {
  const n = hex.replace("#", "");
  return [0, 2, 4].map((i) => {
    const c = parseInt(n.slice(i, i + 2), 16) / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
}

function oklab([r, g, b]) {
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  return [0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s, 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s, 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s];
}

/** OKLab distance of two hex colours as `vision` ("normal", "deutan", "protan") sees them. */
export function separation(a, b, vision) {
  const seen = (hex) => {
    const v = linearRgb(hex);
    return oklab(VISION[vision].map((row) => Math.min(1, Math.max(0, row[0] * v[0] + row[1] * v[1] + row[2] * v[2]))));
  };
  const [x, y] = [seen(a), seen(b)];
  return Math.hypot(x[0] - y[0], x[1] - y[1], x[2] - y[2]);
}

// The raw colours of every palette file: one palette may use another's (the category set).
const primitives = new Map();
for (const file of readdirSync(dir)) {
  for (const m of readFileSync(join(dir, file), "utf8").matchAll(/(--[a-z0-9-]+):\s*(#[0-9a-fA-F]{6})\s*;/g)) primitives.set(m[1], m[2]);
}

function parsePalette(css) {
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
let separated = 0;
const rows = [];
function checkSeparation(set) {
  const worst = [];
  for (const [vision, min] of Object.entries(SEPARATION)) {
    let low = null;
    for (let i = 0; i < CATS.length; i += 1) {
      for (let j = i + 1; j < CATS.length; j += 1) {
        const [a, b] = [set.tokens[CATS[i]], set.tokens[CATS[j]]];
        if (!a || !b) continue; // reported by the contrast check
        const d = separation(a, b, vision);
        separated += 1;
        if (!low || d < low.d) low = { d, pair: `${CATS[i]} / ${CATS[j]}` };
        if (d < min) {
          failures += 1;
          rows.push(`FAIL ${set.palette}/${set.mode}: ${CATS[i]} ${a} and ${CATS[j]} ${b} are ${d.toFixed(3)} apart for ${vision} vision (needs ${min})`);
        }
      }
    }
    if (low) worst.push(`${vision} ${low.d.toFixed(3)} (${low.pair})`);
  }
  if (process.argv.includes("--all")) rows.push(`ok   ${set.palette}/${set.mode}: closest categorical pair: ${worst.join(", ")}`);
}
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
    checkSeparation(set);
    summary.push(`${failures === before ? "pass" : "FAIL"}  ${set.palette} / ${set.mode}`);
  }
}

for (const line of rows) console.log(line);
for (const line of summary) console.log(line);
console.log(`${checked} contrast pairs and ${separated} categorical separations checked across ${summary.length} palette-mode sets, ${failures} failing`);
process.exit(failures ? 1 : 0);
