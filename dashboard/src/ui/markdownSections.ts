/** The little of a hast/mdast node this file and the chat renderer touch. */
export interface TreeNode {
  type: string;
  tagName?: string;
  value?: string;
  properties?: Record<string, unknown>;
  children?: TreeNode[];
}

const level = (node: TreeNode): number | null => (/^h[1-6]$/.test(node.tagName ?? "") ? Number(node.tagName![1]) : null);

const has = (node: TreeNode, tags: ReadonlySet<string>): boolean => tags.has(node.tagName ?? "") || (node.children ?? []).some((child) => has(child, tags));
const WIDE: ReadonlySet<string> = new Set(["table", "pre"]);

const box = (tagName: string, className: string, children: TreeNode[]): TreeNode => ({ type: "element", tagName, properties: { className: [className] }, children });

/** Runs of nodes split where a heading of `depth` starts; the first run may have no heading. */
function split(nodes: readonly TreeNode[], depth: number): TreeNode[][] {
  const runs: TreeNode[][] = [[]];
  for (const node of nodes) {
    if (level(node) === depth) runs.push([]);
    runs[runs.length - 1]!.push(node);
  }
  return runs.filter((run) => run.some((node) => node.type === "element"));
}

/**
 * Groups a document into sections by its headings: `div.sv-part` per section, and
 * neighbours without a table or code block share a `div.sv-columns`, which sets them side by
 * side where there is room. A section's own sub-headings are grouped the same way once.
 * Works on the sanitised tree, so the classes it adds are ours.
 */
export function groupSections(nodes: readonly TreeNode[], nested = false): TreeNode[] {
  const depths = nodes.map(level).filter((value) => value !== null);
  if (depths.length === 0) return [...nodes];
  const depth = Math.min(...depths);
  const out: TreeNode[] = [];
  let columns: TreeNode[] = [];
  const flush = () => {
    if (columns.length > 1) out.push(box("div", "sv-columns", columns));
    else out.push(...columns);
    columns = [];
  };
  for (const run of split(nodes, depth)) {
    if (level(run[0]!) !== depth) {
      flush();
      // Text above the first heading stands on the page; a table there gets a card like the rest.
      const table = nested ? -1 : run.findIndex((node) => has(node, WIDE));
      if (table === -1) out.push(...run);
      else out.push(...run.slice(0, table), box("div", "sv-part", run.slice(table)));
      continue;
    }
    const wide = run.some((node) => has(node, WIDE));
    const inner = nested ? run : [run[0]!, ...groupSections(run.slice(1), true)];
    const part = box("div", nested ? "sv-subpart" : "sv-part", inner);
    // A section that already lays its own sub-sections out in columns needs the full width.
    if (wide || inner.some((node) => (node.properties?.className as string[] | undefined)?.includes("sv-columns"))) {
      flush();
      out.push(part);
    } else columns.push(part);
  }
  flush();
  return out;
}

/** The rehype plugin form of `groupSections`. */
export function rehypeSections() {
  return (tree: TreeNode) => {
    tree.children = groupSections(tree.children ?? []);
  };
}
