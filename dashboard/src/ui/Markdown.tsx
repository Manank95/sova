import ReactMarkdown from "react-markdown";
import rehypeSanitize from "rehype-sanitize";
import remarkGfm from "remark-gfm";
import "../styles/markdown.css";
import { Prose } from "./Prose";

export interface MarkdownProps {
  /** Markdown source. Raw HTML in it is never rendered. */
  source: string;
}

/**
 * Our own Markdown documents (strategy specs) as reading text: the report serif at a
 * 68-character measure. Raw HTML is dropped by the parser and the result is sanitised again,
 * so a script, an inline handler or a `javascript:` link cannot come through. Images are
 * replaced by their alt text, so the page makes no third-party request. Links open in a
 * new tab without handing over the opener. Loaded on demand through `ui/lazy`.
 */
export default function Markdown({ source }: MarkdownProps) {
  return (
    <Prose>
      <div className="sv-markdown">
        <ReactMarkdown
          remarkPlugins={[remarkGfm]}
          rehypePlugins={[rehypeSanitize]}
          skipHtml
          components={{
            a: ({ href, children }) => (
              <a href={href} target="_blank" rel="noopener noreferrer" className="text-accent underline underline-offset-2">
                {children}
              </a>
            ),
            // No image is ever fetched: a remote picture is a request to someone else's server.
            // Its alt text stands in, for inline and reference-style images alike.
            img: ({ alt }) => <>{alt}</>,
            // Wide tables scroll inside themselves instead of widening the page.
            table: ({ children }) => (
              <div className="overflow-x-auto">
                <table>{children}</table>
              </div>
            ),
          }}
        >
          {source}
        </ReactMarkdown>
      </div>
    </Prose>
  );
}
