import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { MAX_MESSAGE_CHARS } from "../../api/chat";
import type { ChatContext } from "../../api/types";
import { Button, Switch } from "../../ui";
import { contextWords, suggestions } from "./pageContext";
import { chatStoreFor } from "./store";

/** The counter appears for the last thousand characters. */
const COUNT_FROM = MAX_MESSAGE_CHARS - 1000;

interface ComposerProps {
  /** A reply is being written: sending is off and Stop is offered. */
  busy: boolean;
  /** Stop was pressed and the server has not closed the turn yet. */
  stopping: boolean;
  /** The conversation is still being created: there is no reply to stop yet. */
  starting?: boolean;
  /** Offer starter questions: the conversation is empty. */
  empty: boolean;
  /** What would be sent as page context; null when there is none to offer. */
  context: ChatContext | null;
  /** Changes when an "Ask about this" button was pressed: the field takes focus. */
  focusKey: number;
  /** Resolves "refused" when nothing was sent, so the text is handed back. */
  onSend: (text: string, context: ChatContext | undefined) => Promise<"sent" | "refused">;
  onStop: () => void;
}

/**
 * The message field. Enter sends, Shift+Enter starts a new line. The chip above it shows
 * exactly what travels with the message as page context, and the switch stops it travelling.
 */
export function Composer({ busy, stopping, starting = false, empty, context, focusKey, onSend, onStop }: ComposerProps) {
  // The draft lives in the chat store, so it survives the dock giving way to the /chat page.
  const store = chatStoreFor(useQueryClient());
  const [text, setTextState] = useState(() => store.draft);
  const setText = (next: string | ((current: string) => string)) =>
    setTextState((current) => {
      const value = typeof next === "function" ? next(current) : next;
      store.draft = value;
      return value;
    });
  const [withContext, setWithContext] = useState(true);
  const field = useRef<HTMLTextAreaElement>(null);
  const id = useId();
  const trimmed = text.trim();
  const over = text.length > MAX_MESSAGE_CHARS;
  const sendable = !busy && trimmed.length > 0 && !over;

  useEffect(() => {
    field.current?.focus();
  }, [focusKey]);

  const send = async () => {
    if (!sendable) return;
    const sent = text;
    setText("");
    if ((await onSend(trimmed, withContext && context ? context : undefined)) === "refused") setText((current) => current || sent);
  };
  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    // Enter while an input method is composing picks a candidate; it does not send.
    if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
    event.preventDefault();
    void send();
  };
  const prompts = empty && !busy && text === "" ? suggestions(withContext ? context : null) : [];
  const words = context ? contextWords(context) : "";

  return (
    <form
      className="flex flex-col gap-1.5 border-t border-line p-pad"
      onSubmit={(event) => {
        event.preventDefault();
        void send();
      }}
    >
      {prompts.length > 0 && (
        <div role="group" aria-label="Suggested questions" className="flex flex-wrap gap-1.5">
          {prompts.map((prompt) => (
            <button
              key={prompt}
              type="button"
              onClick={() => {
                setText(prompt);
                field.current?.focus();
              }}
              className="rounded-control border border-line px-2 py-1 text-left text-data text-muted hover:border-muted hover:text-text"
            >
              {prompt}
            </button>
          ))}
        </div>
      )}
      {context && (
        <div className="flex min-w-0 flex-col gap-0.5">
          <Switch label="Send page context" checked={withContext} onCheckedChange={setWithContext} />
          <p data-context className="m-0 truncate text-data text-muted" title={withContext ? words : undefined}>
            {withContext ? `With the message: ${words}` : "Not sent: the assistant will not know what is on screen."}
          </p>
        </div>
      )}
      <label htmlFor={id} className="sr-only">
        Message
      </label>
      <textarea
        id={id}
        ref={field}
        rows={3}
        value={text}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={onKeyDown}
        placeholder="Ask about the book, a strategy, a call or a report"
        aria-describedby={`${id}-help`}
        aria-invalid={over}
        className="max-h-48 min-h-16 resize-y rounded-control border border-line bg-bg p-2 text-ui text-text"
      />
      <div className="flex items-center gap-2">
        <p id={`${id}-help`} className="m-0 min-w-0 flex-1 text-data text-muted">
          {over
            ? `Too long by ${text.length - MAX_MESSAGE_CHARS} characters; the limit is ${MAX_MESSAGE_CHARS}.`
            : text.length >= COUNT_FROM
              ? `${MAX_MESSAGE_CHARS - text.length} characters left`
              : busy
                ? "A reply is being written. You can type; sending waits for it."
                : "Enter sends, Shift+Enter starts a new line."}
        </p>
        {busy ? (
          // aria-disabled, not disabled: the button keeps focus while the stop is confirmed,
          // and focus goes back to the field so typing can go on.
          <Button
            aria-disabled={stopping || starting}
            onClick={() => {
              if (!stopping && !starting) onStop();
              field.current?.focus();
            }}
          >
            {starting ? "Starting" : stopping ? "Stopping" : "Stop"}
          </Button>
        ) : (
          <Button type="submit" variant="primary" disabled={!sendable}>
            Send
          </Button>
        )}
      </div>
    </form>
  );
}
