import { useEffect, useRef, type MouseEvent, type ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import rehypeSanitize from "rehype-sanitize";
import remarkGfm from "remark-gfm";
import "../styles/markdown.css";
import { cx } from "./cx";
import "./markdownSections.css";
import { rehypeSections } from "./markdownSections";
import { Prose } from "./Prose";

/** A heading of the document, in order. `show` scrolls to it. */
export interface MarkdownHeading {
  text: string;
  level: number;
  show: () => void;
}

export interface MarkdownProps {
  /** Markdown source. Raw HTML in it is never rendered. */
  source: string;
  /** Lay the document out as section cards over the full width, for a page of its own. */
  sections?: boolean;
  /** Called with the document's headings once it is on screen, for a contents list. */
  onHeadings?: (headings: MarkdownHeading[]) => void;
}

const PLAIN = [rehypeSanitize];
const SECTIONS = [rehypeSanitize, rehypeSections];

function readHeadings(root: HTMLElement): MarkdownHeading[] {
  return [...root.querySelectorAll<HTMLElement>("h1, h2, h3, h4, h5, h6")].map((heading) => ({
    text: heading.textContent ?? "",
    level: Number(heading.tagName[1]),
    show: () => {
      heading.tabIndex = -1;
      heading.focus({ preventScroll: true });
      heading.scrollIntoView?.({ block: "start" });
    },
  }));
}

/** A path on this site ("/strategies/x") or a place on this page ("#fn-1"); never "//host". */
const isLocal = (href: string) => (href.startsWith("/") && !href.startsWith("//")) || href.startsWith("#");

/** Same-page links (footnotes): the sanitiser prefixes ids, so look for both forms. */
function toAnchor(event: MouseEvent<HTMLAnchorElement>, href: string) {
  event.preventDefault();
  const id = decodeURIComponent(href.slice(1));
  const target = document.getElementById(id) ?? document.getElementById(`user-content-${id}`) ?? document.getElementById(id.replace(/^user-content-/, ""));
  target?.scrollIntoView?.({ block: "nearest" });
}

/**
 * A link in a document. Reports quote fetched text, so an address in one is somebody else's:
 * it is live only when it stays on this site. Anything else (http, a bare www, a
 * protocol-relative `//host`, mailto) is shown as its text followed by the address as text,
 * with no `href`. That also covers the addresses GFM turns into links by itself.
 */
function DocumentLink({ href, id, children }: { href?: string; id?: string; children?: ReactNode }) {
  if (href && isLocal(href)) {
    return (
      <a href={href} id={id} onClick={href.startsWith("#") ? (event) => toAnchor(event, href) : undefined} className="text-accent underline underline-offset-2">
        {children}
      </a>
    );
  }
  const text = typeof children === "string" ? children : Array.isArray(children) && children.every((child) => typeof child === "string") ? children.join("") : null;
  // An address written out as its own text is shown once.
  const same = href !== undefined && text !== null && (text === href || href.replace(/^[a-z]+:(\/\/)?/i, "") === text);
  return (
    <span data-link="external">
      {children}
      {href && !same && <span className="break-all text-muted"> ({href})</span>}
    </span>
  );
}

/**
 * Our own Markdown documents (strategy specs, reports) as reading text in the report serif:
 * tables take the full width, lines of text stop at a readable length. Raw HTML is dropped by the parser and the result is sanitised again,
 * so a script, an inline handler or a `javascript:` link cannot come through. Images are
 * replaced by their alt text and only same-site links are live, so the page makes no
 * third-party request and offers no third-party link. Loaded on demand through `ui/lazy`.
 */
export default function Markdown({ source, sections = false, onHeadings }: MarkdownProps) {
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (root.current) onHeadings?.(readHeadings(root.current));
  }, [source, onHeadings]);
  return (
    <Prose wide>
      <div className={cx(sections && "sv-document")}>
        <div ref={root} className={cx("sv-markdown", sections && "sv-sections")}>
          <ReactMarkdown
            remarkPlugins={[remarkGfm]}
            rehypePlugins={sections ? SECTIONS : PLAIN}
            skipHtml
            components={{
              // `id` is kept: a footnote's back-link points at the reference it came from.
              a: ({ href, id, children }) => (
                <DocumentLink href={href} id={id}>
                  {children}
                </DocumentLink>
              ),
              // No image is ever fetched: a remote picture is a request to someone else's server.
              // Its alt text stands in, for inline and reference-style images alike.
              img: ({ alt }) => <>{alt}</>,
              // Wide tables scroll inside themselves instead of widening the page; in print the
              // box is undone so the whole table is on paper (styles/print.css).
              table: ({ children }) => (
                <div className="sv-table overflow-x-auto">
                  <table>{children}</table>
                </div>
              ),
            }}
          >
            {source}
          </ReactMarkdown>
        </div>
      </div>
    </Prose>
  );
}
