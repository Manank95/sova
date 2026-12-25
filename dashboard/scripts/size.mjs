#!/usr/bin/env node
// Weight budget of the first load of the Desk (docs/design/p5-ui-refresh.md):
//   JavaScript <= 350 KB gzip, fonts <= 120 KB. Raised on 2026-12-25 from 180 and 66: the owner
//   prefers a richer interface over a minimal first load (docs/design/p5-ui-refresh.md).
// Reads the built bundle in dist/ (run `pnpm build` first; `pnpm size` does). "First load of /"
// is the entry script, the Desk route chunk, and everything either imports statically; chunks
// reached only through import() are listed as on-demand. Initial fonts are the @font-face files
// in the first-load CSS whose unicode-range covers basic Latin - the ones a browser fetches to
// draw the Desk. Faces for other ranges (latin-ext, fetched for a glyph such as the rupee sign)
// and other font sets are listed but not counted.
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { gzipSync } from "node:zlib";

const JS_BUDGET_KB = 350;
const FONT_BUDGET_KB = 120;
const ROUTE_CHUNK = /^Desk-[\w-]+\.js$/;

// Another build directory can be named as the first argument.
const dist = process.argv[2] ?? join(dirname(fileURLToPath(import.meta.url)), "../dist");
const assets = join(dist, "assets");
if (!existsSync(join(dist, "index.html"))) {
  console.error("dist/index.html not found: run `pnpm build` first");
  process.exit(2);
}

const kb = (bytes) => (bytes / 1024).toFixed(1).padStart(7);
const gzip = (file) => gzipSync(readFileSync(join(assets, file))).length;
const files = readdirSync(assets);
const html = readFileSync(join(dist, "index.html"), "utf8");
const fromHtml = (pattern) => [...html.matchAll(pattern)].map((m) => m[1].split("/").pop());

// --- JavaScript: walk static imports from the entry and the Desk chunk
const initial = new Set();
const walk = (file) => {
  if (initial.has(file) || !files.includes(file)) return;
  initial.add(file);
  const code = readFileSync(join(assets, file), "utf8");
  for (const m of code.matchAll(/(?:import|from)\s*["']\.\/([^"']+\.js)["']/g)) walk(m[1]);
};
fromHtml(/<script[^>]+src="([^"]+\.js)"/g).forEach(walk);
fromHtml(/<link[^>]+rel="modulepreload"[^>]+href="([^"]+\.js)"/g).forEach(walk);
const route = files.find((file) => ROUTE_CHUNK.test(file));
if (!route) {
  console.error("No Desk-*.js chunk in dist/assets: the route chunk name changed; update ROUTE_CHUNK");
  process.exit(2);
}
walk(route);

const js = files.filter((file) => file.endsWith(".js")).map((file) => ({ file, gz: gzip(file), first: initial.has(file) }));
js.sort((a, b) => Number(b.first) - Number(a.first) || b.gz - a.gz);
console.log("JavaScript (gzip)");
for (const chunk of js) console.log(`${kb(chunk.gz)} KB  ${chunk.first ? "first load" : "on demand "}  ${chunk.file}`);
const jsTotal = js.filter((chunk) => chunk.first).reduce((sum, chunk) => sum + chunk.gz, 0);

// --- CSS and fonts
const css = files.filter((file) => file.endsWith(".css"));
const firstCss = new Set(fromHtml(/<link[^>]+rel="stylesheet"[^>]+href="([^"]+\.css)"/g));
for (const file of css) if (file.startsWith("Desk-")) firstCss.add(file);
console.log("\nCSS (gzip)");
for (const file of css) console.log(`${kb(gzip(file))} KB  ${firstCss.has(file) ? "first load" : "on demand "}  ${file}`);

const fonts = new Map(); // file -> first load?
for (const file of css) {
  const text = readFileSync(join(assets, file), "utf8");
  for (const face of text.matchAll(/@font-face\s*\{[^}]*\}/g)) {
    const range = face[0].match(/unicode-range:([^;}]*)/i)?.[1] ?? "";
    // Minifiers shorten U+0000-00FF to U+0-FF or U+??.
    const latin = range === "" || /U\+(?:\?\?|0{1,4}-0{0,2}FF)(?![0-9A-F?])/i.test(range);
    for (const url of face[0].matchAll(/url\(["']?([^"')]+\.woff2?)["']?\)/g)) {
      const name = url[1].split("/").pop();
      fonts.set(name, (fonts.get(name) ?? false) || (firstCss.has(file) && latin));
    }
  }
}
console.log("\nFonts (woff2, already compressed)");
let fontTotal = 0;
for (const [file, first] of [...fonts].sort((a, b) => Number(b[1]) - Number(a[1]) || a[0].localeCompare(b[0]))) {
  const size = statSync(join(assets, file)).size;
  if (first) fontTotal += size;
  console.log(`${kb(size)} KB  ${first ? "first load" : "on demand "}  ${file}`);
}

const jsOk = jsTotal <= JS_BUDGET_KB * 1024;
const fontOk = fontTotal <= FONT_BUDGET_KB * 1024;
console.log(`\nFirst load of /: JavaScript ${kb(jsTotal).trim()} KB gzip (budget ${JS_BUDGET_KB}) ${jsOk ? "ok" : "OVER BUDGET"}`);
console.log(`First load of /: fonts ${kb(fontTotal).trim()} KB (budget ${FONT_BUDGET_KB}) ${fontOk ? "ok" : "OVER BUDGET"}`);
process.exit(jsOk && fontOk ? 0 : 1);
