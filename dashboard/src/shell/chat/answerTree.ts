import { defaultSchema, type Options as Schema } from "rehype-sanitize";
import type { TreeNode } from "../../ui/markdownSections";

// The two passes that make a parsed answer safe to show and give Sova's own marks to it. An
// answer is model text over fetched, untrusted content: whatever Markdown allows that would
// fetch, link out or hide words is turned into plain text before anything is rendered.

/** An mdast node: the fields of a link, an image and a source position as well. */
interface MarkdownNode extends TreeNode {
  url?: string;
  alt?: string | null;
  position?: { start: { offset?: number }; end: { offset?: number } };
  data?: { hName: string; hProperties: Record<string, string> };
  children?: MarkdownNode[];
}

/** The first segments of the dashboard's own pages (router.tsx). A path elsewhere on this host
 * (`/api/...`, `/docs`) is not a page and is shown as text like any other address. */
const PAGES: ReadonlySet<string> = new Set(["strategies", "portfolio", "instruments", "intelligence", "calls", "themes", "news", "graph", "map", "reports", "review", "ops", "settings", "chat"]);

const HERE = "http://sova.invalid";

/** A path to one of the dashboard's pages; never `//host`, never a scheme, never the API. */
export function isPage(href: string): boolean {
  if (!href.startsWith("/")) return false;
  // Resolved as the browser will: "/ops/../api" and "/ops/%2e%2e/api" are "/api", "/\\host" is a host.
  let url: URL;
  try {
    url = new URL(href, HERE);
  } catch {
    return false;
  }
  if (url.origin !== HERE) return false;
  const first = url.pathname.split("/")[1] ?? "";
  return url.pathname === "/" || PAGES.has(first);
}

/** Nobody writes deeper than this; the renderer recurses once per level and overflows the stack. */
const MAX_DEPTH = 40;
/** Emphasis marks in one paragraph past which matching them takes seconds. */
const MAX_MARKS = 1000;

/** Checked before parsing, because the parsing itself is what would freeze the page. */
export const tooMarkedUp = (source: string): boolean => source.length > MAX_MARKS && source.split(/\n\s*\n/).some((block) => (block.match(/[*_]/g)?.length ?? 0) > MAX_MARKS);

function tooDeep(tree: MarkdownNode): boolean {
  const left: [MarkdownNode, number][] = [[tree, 0]];
  for (let next = left.pop(); next; next = left.pop()) {
    const [node, depth] = next;
    if (depth > MAX_DEPTH) return true;
    for (const child of node.children ?? []) left.push([child, depth + 1]);
  }
  return false;
}

const text = (value: string): MarkdownNode => ({ type: "text", value });
const span = (link: "external" | "address", children: MarkdownNode[]): MarkdownNode => ({ type: "emphasis", data: { hName: "span", hProperties: { dataLink: link } }, children });

/** Reference links, footnotes and their definitions: shown as they were typed. A definition
 * would otherwise vanish from the page, and `[1]: ...` would turn every `[1]` into a link. */
const AS_TYPED: ReadonlySet<string> = new Set(["definition", "footnoteDefinition", "linkReference", "imageReference", "footnoteReference"]);
const BLOCKS: ReadonlySet<string> = new Set(["root", "blockquote", "listItem"]);

/** remark plugin: only links to our own pages stay links; HTML, images, other addresses and
 * references become their own text. An answer nested past all sense is left as typed. */
export function remarkInert() {
  return (tree: MarkdownNode, file: { value: unknown }) => {
    const source = String(file.value);
    if (tooDeep(tree)) {
      tree.children = [{ type: "paragraph", children: [text(source)] }];
      return;
    }
    const typed = (node: MarkdownNode) => source.slice(node.position?.start.offset ?? 0, node.position?.end.offset ?? 0);
    const visit = (parent: MarkdownNode) => {
      parent.children = (parent.children ?? []).flatMap((node): MarkdownNode[] => {
        const plain = node.type === "html" ? (node.value ?? "") : AS_TYPED.has(node.type) ? typed(node) : null;
        if (plain !== null) return BLOCKS.has(parent.type) ? [{ type: "paragraph", children: [text(plain)] }] : [text(plain)];
        if (node.type === "image") return [span("external", [text(node.alt ?? ""), text(" "), span("address", [text(`(${node.url ?? ""})`)])])];
        visit(node);
        if (node.type !== "link") return [node];
        const url = node.url ?? "";
        // An address the parser linked by itself ("www.example.com") is just those words.
        if (!typed(node).startsWith("[")) return node.children ?? [];
        return isPage(url) ? [node] : [span("external", [...(node.children ?? []), text(" "), span("address", [text(`(${url})`)])])];
      });
    };
    visit(tree);
  };
}

/** The sanitiser's own list plus the one attribute `remarkInert` sets. */
export const answerSchema: Schema = { ...defaultSchema, attributes: { ...defaultSchema.attributes, span: [...(defaultSchema.attributes?.span ?? []), "dataLink"] } };

const CITE = /\[(\d{1,4})\]/g;
const element = (tagName: string, properties: Record<string, unknown> = {}, children: TreeNode[] = []): TreeNode => ({ type: "element", tagName, properties, children });

/** `[n]` outside code and links becomes `<cite data-n>`; line breaks are kept. */
function marks(value: string, cites: boolean): TreeNode[] {
  const out: TreeNode[] = [];
  const run = (words: string) =>
    words.split("\n").forEach((line, row) => {
      if (row > 0) out.push(element("br"));
      if (line) out.push(isolated(line));
    });
  let at = 0;
  for (const match of cites ? value.matchAll(CITE) : []) {
    run(value.slice(at, match.index));
    out.push(element("cite", { dataN: match[1] }));
    at = match.index + match[0].length;
  }
  run(value.slice(at));
  return out;
}

const isolated = (value: string): TreeNode => element("bdi", {}, [{ type: "text", value }]);

/** rehype plugin, after the sanitiser: citations as `<cite>`, and every run of text in its own
 * `<bdi>`, so an override character cannot reorder the chips and words around it. */
export function rehypeAnswer() {
  return (tree: TreeNode) => {
    const visit = (parent: TreeNode, code: boolean, link: boolean) => {
      parent.children = (parent.children ?? []).flatMap((node): TreeNode[] => {
        if (node.type === "text") {
          const value = node.value ?? "";
          if (code) return [isolated(value)];
          return value.trim() === "" ? [node] : marks(value, !link);
        }
        visit(node, code || node.tagName === "code", link || node.tagName === "a");
        return [node];
      });
    };
    visit(tree, false, false);
  };
}
