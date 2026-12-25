import { useRouter } from "@tanstack/react-router";
import { createContext, memo, useContext, type ReactNode } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import rehypeSanitize from "rehype-sanitize";
import remarkGfm from "remark-gfm";
import type { ChatRef } from "../../api/types";
import { cx, Untrusted } from "../../ui";
import { answerSchema, isPage, rehypeAnswer, remarkInert, tooMarkedUp } from "./answerTree";
import { RefChip } from "./refs";

export interface AnswerProps {
  source: string;
  /** The session's numbered rows: `[n]` in the text becomes a chip for row n. */
  refs: ReadonlyMap<number, ChatRef>;
  onOpen: (ref: ChatRef) => void;
}

const Cites = createContext<Pick<AnswerProps, "refs" | "onOpen">>({ refs: new Map(), onOpen: () => undefined });

function Cite({ n }: { n: string }) {
  const { refs, onOpen } = useContext(Cites);
  const ref = refs.get(Number(n));
  // A number no tool gave out is not a citation.
  return ref ? <RefChip source={ref} onOpen={onOpen} className="mx-px" /> : <Untrusted>[{n}]</Untrusted>;
}

function PageLink({ href, children }: { href?: string; children?: ReactNode }) {
  const router = useRouter();
  if (!href || !isPage(href)) return <>{children}</>;
  return (
    // Through the router, so following it does not reload the page under a reply in flight.
    <a
      href={href}
      onClick={(event) => {
        event.preventDefault();
        router.history.push(href);
      }}
      className="text-accent underline underline-offset-2"
    >
      {children}
    </a>
  );
}

/** A cell longer than this is prose: it keeps a readable width and the table scrolls, rather
 * than breaking into one word a line on a narrow screen. */
const SENTENCE = 28;
type TextNode = { type: string; value?: string; children?: readonly unknown[] };
const textLength = (node: TextNode): number => (node.type === "text" ? (node.value?.length ?? 0) : ((node.children ?? []) as TextNode[]).reduce((sum, child) => sum + textLength(child), 0));

// Hairlines and a left rule, never a box or an icon: nothing the model writes looks like one
// of Sova's own framed notes. Headings start at level three, under the page's own.
const COMPONENTS: Components = {
  p: ({ children }) => <p className="m-0">{children}</p>,
  h1: ({ children }) => <h3 className="m-0 mt-1.5 text-body font-semibold first:mt-0">{children}</h3>,
  h2: ({ children }) => <h3 className="m-0 mt-1.5 text-body font-semibold first:mt-0">{children}</h3>,
  h3: ({ children }) => <h4 className="m-0 mt-1 text-ui font-semibold first:mt-0">{children}</h4>,
  h4: ({ children }) => <h4 className="m-0 mt-1 text-ui font-semibold first:mt-0">{children}</h4>,
  h5: ({ children }) => <h5 className="m-0 text-ui font-semibold text-muted">{children}</h5>,
  h6: ({ children }) => <h5 className="m-0 text-ui font-semibold text-muted">{children}</h5>,
  strong: ({ children }) => <strong className="font-semibold">{children}</strong>,
  ul: ({ children }) => <ul className="m-0 flex list-disc flex-col gap-1 pl-5 marker:text-muted">{children}</ul>,
  ol: ({ children, start }) => <ol start={start} className="m-0 flex list-decimal flex-col gap-1 pl-6 marker:text-muted">{children}</ol>,
  li: ({ children }) => <li className="[&>ol]:mt-1 [&>p+p]:mt-1.5 [&>ul]:mt-1">{children}</li>,
  // A task box is a mark, not a control.
  input: ({ checked }) => <span className="font-data">{checked ? "[x]" : "[ ]"}</span>,
  blockquote: ({ children }) => <blockquote className="m-0 flex flex-col gap-2 border-l-2 border-line pl-3 text-muted">{children}</blockquote>,
  pre: ({ children }) => <pre className="m-0 overflow-x-auto border-l-2 border-line pl-3 font-data text-data whitespace-pre-wrap [&>code]:bg-transparent [&>code]:p-0">{children}</pre>,
  hr: () => <hr className="m-0 w-full border-0 border-t border-line" />,
  table: ({ children }) => (
    <div className="max-w-full overflow-x-auto">
      <table className="w-full border-collapse text-data">{children}</table>
    </div>
  ),
  th: ({ children, style }) => <th style={style} className="border-b border-line py-1.5 pr-4 text-left align-bottom font-semibold text-muted [overflow-wrap:normal]">{children}</th>,
  td: ({ children, style, node }) => <td style={style} className={cx("border-b border-line py-1.5 pr-4 align-top [overflow-wrap:normal]", node && textLength(node) > SENTENCE && "min-w-56")}>{children}</td>,
  a: ({ href, children }) => <PageLink href={href}>{children}</PageLink>,
  // `remarkInert` leaves no image; this keeps one from ever being fetched if that changed.
  img: ({ alt }) => <>{alt}</>,
  cite: ({ node }) => <Cite n={String(node?.properties.dataN ?? "")} />,
};

// One tilde is "about" in this subject ("~5%"), so only two strike text out.
const REMARK: React.ComponentProps<typeof ReactMarkdown>["remarkPlugins"] = [[remarkGfm, { singleTilde: false }], remarkInert];
const REHYPE: React.ComponentProps<typeof ReactMarkdown>["rehypePlugins"] = [[rehypeSanitize, answerSchema], rehypeAnswer];

/** Parsed once per source, whatever happens to the citations around it. */
const Parsed = memo(function Parsed({ source }: { source: string }) {
  if (tooMarkedUp(source)) {
    return (
      <p className="m-0 whitespace-pre-wrap">
        <Untrusted>{source}</Untrusted>
      </p>
    );
  }
  return (
    <ReactMarkdown remarkPlugins={REMARK} rehypePlugins={REHYPE} components={COMPONENTS}>
      {source}
    </ReactMarkdown>
  );
});

/**
 * An answer as Markdown, through the same parser and sanitiser as `ui/Markdown` but stricter,
 * because it is model text over fetched content: HTML is shown as typed, nothing is fetched,
 * and only links to our own pages are live (`answerTree`). Loaded on demand by `AnswerText`.
 */
export default function AnswerMarkdown({ source, refs, onOpen }: AnswerProps) {
  return (
    <Cites value={{ refs, onOpen }}>
      {/* The parser drops a leading byte-order mark, which would shift every source position. */}
      <Parsed source={source.replace(/^\uFEFF/, "")} />
    </Cites>
  );
}
