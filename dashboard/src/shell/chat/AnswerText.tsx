import { useRouter } from "@tanstack/react-router";
import { Fragment, memo, useMemo, type ReactNode } from "react";
import type { ChatRef } from "../../api/types";
import { Untrusted } from "../../ui";
import { RefChip } from "./refs";

// An answer is model text that paraphrases fetched content, so it is laid out here and never
// handed to an HTML or Markdown engine: every character ends up in a text node. What is
// understood is small on purpose: paragraphs, bullet and numbered lists, headings as a bold
// line, fenced code, **bold**, `code`, and `[n]` citations. A link is live only when it stays
// on this site; any other address is shown as its text. Nothing is fetched, no image is shown.

type Block =
  | { type: "p"; lines: string[] }
  | { type: "h"; text: string }
  | { type: "ul" | "ol"; items: string[] }
  | { type: "code"; text: string };

const BULLET = /^\s*[-*•]\s+(.*)$/;
const NUMBERED = /^\s*\d{1,3}[.)]\s+(.*)$/;
const HEADING = /^\s*#{1,6}\s+(.*)$/;
const FENCE = /^\s*```/;

function toBlocks(source: string): Block[] {
  const blocks: Block[] = [];
  let code: string[] | null = null;
  for (const line of source.replace(/\r\n?/g, "\n").split("\n")) {
    if (FENCE.test(line)) {
      if (code) blocks.push({ type: "code", text: code.join("\n") });
      code = code ? null : [];
      continue;
    }
    if (code) {
      code.push(line);
      continue;
    }
    const last = blocks[blocks.length - 1];
    const heading = HEADING.exec(line);
    const bullet = BULLET.exec(line);
    const numbered = NUMBERED.exec(line);
    if (line.trim() === "") blocks.push({ type: "p", lines: [] });
    else if (heading) blocks.push({ type: "h", text: heading[1]! });
    else if (bullet && last?.type === "ul") last.items.push(bullet[1]!);
    else if (bullet) blocks.push({ type: "ul", items: [bullet[1]!] });
    else if (numbered && last?.type === "ol") last.items.push(numbered[1]!);
    else if (numbered) blocks.push({ type: "ol", items: [numbered[1]!] });
    else if (last?.type === "p") last.lines.push(line);
    else if ((last?.type === "ul" || last?.type === "ol") && /^\s+\S/.test(line)) last.items[last.items.length - 1] += ` ${line.trim()}`;
    else blocks.push({ type: "p", lines: [line] });
  }
  if (code) blocks.push({ type: "code", text: code.join("\n") }); // a fence still open while streaming
  return blocks.filter((block) => block.type !== "p" || block.lines.length > 0);
}

/** The first segments of the dashboard's own pages (router.tsx). A path elsewhere on this host
 * (`/api/...`, `/docs`) is not a page and is shown as text like any other address. */
const PAGES: ReadonlySet<string> = new Set(["strategies", "portfolio", "instruments", "intelligence", "calls", "themes", "news", "graph", "map", "reports", "review", "ops", "settings", "chat"]);

/** A path to one of the dashboard's pages; never `//host`, never a scheme, never the API. */
function isPage(href: string): boolean {
  if (!href.startsWith("/") || href.startsWith("//") || href.startsWith("/\\")) return false;
  const first = href.slice(1).split(/[/?#]/, 1)[0] ?? "";
  return first === "" || PAGES.has(first);
}

// One pass over a line: citation, link, bold, code. Anything else is text.
const INLINE = /\[(\d{1,4})\]|\[([^\]\n]{1,200})\]\(([^)\s]{1,500})\)|\*\*([^*\n]+)\*\*|`([^`\n]+)`/g;

interface InlineProps {
  text: string;
  refs: ReadonlyMap<number, ChatRef>;
  onOpen: (ref: ChatRef) => void;
}

/** Text runs are direction-isolated, so an override character in the answer cannot reorder
 * the chips and words around it. */
function Inline({ text, refs, onOpen }: InlineProps) {
  const router = useRouter();
  const out: ReactNode[] = [];
  let at = 0;
  const run = (value: string, key: number) => value && out.push(<Untrusted key={key}>{value}</Untrusted>);
  for (const match of text.matchAll(INLINE)) {
    const [whole, cite, linkText, href, bold, code] = match;
    const start = match.index;
    run(text.slice(at, start), at);
    at = start + whole.length;
    const ref = cite ? refs.get(Number(cite)) : undefined;
    if (ref) out.push(<RefChip key={`c${start}`} source={ref} onOpen={onOpen} className="mx-0.5 align-baseline" />);
    else if (linkText !== undefined && href !== undefined && isPage(href)) {
      out.push(
        // Through the router, so following it does not reload the page under a reply in flight.
        <a
          key={`a${start}`}
          href={href}
          onClick={(event) => {
            event.preventDefault();
            router.history.push(href);
          }}
          className="text-accent underline underline-offset-2"
        >
          <Untrusted>{linkText}</Untrusted>
        </a>,
      );
    } else if (linkText !== undefined && href !== undefined) {
      // Somebody else's address: its words, then the address as text. No href.
      out.push(
        <span key={`x${start}`} data-link="external">
          <Untrusted>{linkText}</Untrusted> <Untrusted className="text-muted">({href})</Untrusted>
        </span>,
      );
    } else if (bold !== undefined) out.push(<strong key={`b${start}`} className="font-semibold"><Untrusted>{bold}</Untrusted></strong>);
    else if (code !== undefined) out.push(<code key={`k${start}`}><Untrusted>{code}</Untrusted></code>);
    else run(whole, start); // a number no tool gave out is not a citation
  }
  run(text.slice(at), at);
  return <>{out}</>;
}

interface AnswerTextProps {
  source: string;
  /** The session's numbered rows: `[n]` in the text becomes a chip for row n. */
  refs: ReadonlyMap<number, ChatRef>;
  onOpen: (ref: ChatRef) => void;
}

/** Parsed once per source: a stored answer is not parsed again while another one streams. */
export const AnswerText = memo(function AnswerText({ source, refs, onOpen }: AnswerTextProps) {
  const blocks = useMemo(() => toBlocks(source), [source]);
  const inline = (text: string) => <Inline text={text} refs={refs} onOpen={onOpen} />;
  return (
    <div data-answer className="flex flex-col gap-2 text-ui [overflow-wrap:anywhere]">
      {blocks.map((block, index) => {
        if (block.type === "h") return <p key={index} className="m-0 font-semibold">{inline(block.text)}</p>;
        // A rule at the left and no box: nothing the model writes looks like one of our notes.
        if (block.type === "code") return <pre key={index} className="m-0 overflow-x-auto border-l-2 border-line pl-2 font-data text-data whitespace-pre-wrap"><Untrusted>{block.text}</Untrusted></pre>;
        if (block.type === "p") {
          return (
            <p key={index} className="m-0">
              {block.lines.map((line, row) => (
                <Fragment key={row}>
                  {row > 0 && <br />}
                  {inline(line)}
                </Fragment>
              ))}
            </p>
          );
        }
        const List = block.type;
        return (
          <List key={index} className={`m-0 flex flex-col gap-0.5 pl-5 ${block.type === "ul" ? "list-disc" : "list-decimal"}`}>
            {block.items.map((item, row) => (
              <li key={row}>{inline(item)}</li>
            ))}
          </List>
        );
      })}
    </div>
  );
});
