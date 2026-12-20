#!/usr/bin/env node
// Lint guard for the token layers (docs/design/p5-dashboard-plan.md §7.4): outside src/styles,
// no raw colour, no pixel or non-token radius, no font family name. A look change must stay a
// change to the token files, so anything that bypasses them fails here.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const src = join(root, "src");

const COLOUR = [
  [/(?<![\w&])#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})\b/, "raw hex colour: use a token utility (bg-surface, text-muted)"],
  [/\b(?:rgba?|hsla?|oklch|oklab)\(\s*[\d.]/, "raw colour function: use a token utility"],
];
const RADIUS = [
  [/\brounded(?:-[trblse]{1,2})?-\[/, "arbitrary radius: use rounded-cell, rounded-control or rounded-panel"],
  [/\brounded(?:-[trblse]{1,2})?-(?:xs|sm|md|lg|xl|2xl|3xl|4xl|none)\b/, "non-token radius: use rounded-cell, rounded-control or rounded-panel"],
  [/\brounded(?=["'`\s])/, "bare `rounded`: use rounded-cell, rounded-control or rounded-panel"],
  [/border-?radius\s*:\s*["']?\d/i, "pixel radius: use var(--sv-radius-*)"],
];
const FONT = [
  [/font-?family/i, "font-family: use font-ui, font-data or font-prose"],
  [/\bfont-\[/, "arbitrary font: use font-ui, font-data or font-prose"],
  [/\bfont-(?:sans|serif|mono)\b/, "Tailwind default font: use font-ui, font-data or font-prose"],
  [/IBM Plex|Source Serif|Geist (?:Sans|Mono)|Helvetica|Arial|Georgia|Menlo|Roboto|Segoe UI|system-ui|sans-serif|monospace/, "font name: fonts are named only in src/styles"],
];

function* walk(dir) {
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) yield* walk(path);
    else yield path;
  }
}

const problems = [];
let scanned = 0;
for (const path of walk(src)) {
  const rel = relative(root, path);
  if (rel.startsWith(join("src", "styles"))) continue;
  const isTsx = path.endsWith(".tsx");
  const isTs = path.endsWith(".ts") && !path.endsWith(".d.ts");
  const isCss = path.endsWith(".css");
  if (!isTsx && !isTs && !isCss) continue;
  scanned += 1;
  // Font names are checked in components and CSS; plain .ts may describe a font set in words.
  const rules = [...COLOUR, ...RADIUS, ...(isTs ? [] : FONT)];
  readFileSync(path, "utf8")
    .split("\n")
    .forEach((line, index) => {
      for (const [pattern, message] of rules) {
        if (pattern.test(line)) problems.push(`${rel}:${index + 1}  ${message}\n    ${line.trim().slice(0, 140)}`);
      }
    });
}

for (const problem of problems) console.log(problem);
console.log(`${scanned} files scanned outside src/styles, ${problems.length} token violations`);
process.exit(problems.length ? 1 : 0);
