/** Above this many characters a report is shown as plain text: parsing that much Markdown
 * holds the tab for seconds (about 2 s at 200 KB, never finishing at 1 MB). */
export const PLAIN_TEXT_FROM = 250_000;

const HEADING = /^(#{1,6})\s+(.*?)\s*#*\s*$/;

/** The body without its first top-level heading when that heading opens the document: the
 * page already shows the title as its own heading, and a page has one. */
export function withoutTitle(markdown: string): string {
  const lines = markdown.split("\n");
  const first = lines.findIndex((line) => line.trim() !== "");
  if (first === -1 || !/^#\s+\S/.test(lines[first]!)) return markdown;
  return lines.slice(first + 1).join("\n").replace(/^\n+/, "");
}

/**
 * The body without the section under `heading` (up to the next heading of the same or a
 * higher level). Used for the writer's "what changed" section, which the page lifts into a
 * box above the report, so it is not read twice in a row.
 */
export function withoutSection(markdown: string, heading: string | null | undefined): string {
  if (!heading) return markdown;
  const lines = markdown.split("\n");
  const start = lines.findIndex((line) => HEADING.exec(line)?.[2] === heading.trim());
  if (start === -1) return markdown;
  const level = HEADING.exec(lines[start]!)![1]!.length;
  let end = lines.length;
  for (let index = start + 1; index < lines.length; index += 1) {
    const match = HEADING.exec(lines[index]!);
    if (match && match[1]!.length <= level) {
      end = index;
      break;
    }
  }
  return [...lines.slice(0, start), ...lines.slice(end)].join("\n");
}
