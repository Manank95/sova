/** A stored strategy name is a title and then its method: "Call follower (learning mode): one
 * small paper position per scored call". The screens lead with the title. */
export function strategyTitle(name: string, key: string): string {
  const rule = /^null baseline:\s*(.+)$/i.exec(name);
  if (rule) return `Simple rule: ${rule[1]}`;
  return name.split(/\s*[(:]/, 1)[0]!.trim() || key;
}

/** What the title leaves out, as a sentence of its own; empty when the title says it all. */
export function strategyMethod(name: string): string {
  if (/^null baseline:/i.test(name)) return "A rule with no intelligence in it, kept to compare the other strategies with.";
  const cut = name.search(/\s*[(:]/);
  if (cut < 0) return "";
  const rest = name.slice(cut).replace(/^\s*:?\s*/, "").replace(/^\(([^)]*)\)/, "$1").trim();
  return rest ? `${rest[0]!.toUpperCase()}${rest.slice(1)}` : "";
}
