import { Component, lazy, memo, Suspense, type ComponentType, type ReactNode } from "react";
import { Untrusted } from "../../ui";
import type { AnswerProps } from "./AnswerMarkdown";

// An answer is model text that paraphrases fetched content. It is rendered by
// `AnswerMarkdown`, which shows HTML as typed text, fetches nothing, and keeps a link live only
// when it stays on one of our pages. The parser is a chunk of its own, so a page without a
// conversation does not load it; until it is here the answer is shown as plain text.

const Plain = ({ source }: { source: string }) => (
  <p className="m-0 whitespace-pre-wrap">
    <Untrusted>{source}</Untrusted>
  </p>
);

/** Starts loading the renderer; called when a conversation opens, ahead of the first answer. */
export const loadAnswerMarkdown = () => import("./AnswerMarkdown");

// The words matter more than their layout: if the chunk cannot be loaded they stay plain.
const AnswerMarkdown = lazy<ComponentType<AnswerProps>>(() => loadAnswerMarkdown().catch(() => ({ default: Plain })));

/** The last guard: an answer the renderer cannot take is shown as plain text, so one stored
 * reply can never take the page down with it. */
class PlainOnError extends Component<{ source: string; children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    return this.state.failed ? <Plain source={this.props.source} /> : this.props.children;
  }
}

/** Memoised: a stored answer is not rendered again while another one streams. */
export const AnswerText = memo(function AnswerText(props: AnswerProps) {
  return (
    <div data-answer className="flex min-w-0 flex-col gap-2.5 text-ui leading-relaxed [overflow-wrap:anywhere]">
      <PlainOnError source={props.source}>
        <Suspense fallback={<Plain source={props.source} />}>
          <AnswerMarkdown {...props} />
        </Suspense>
      </PlainOnError>
    </div>
  );
});
