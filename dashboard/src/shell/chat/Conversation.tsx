import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { chatSessionQuery, chatUsageQuery } from "../../api/chat";
import { ApiError } from "../../api/client";
import { explainError } from "../../api/errors";
import type { ChatContext } from "../../api/types";
import { useNow } from "../../lib/useNow";
import { useStable } from "../../lib/useStable";
import { useMe } from "../MeContext";
import { Button, EmptyState, ErrorState, Icon, IconButton, SkeletonRows } from "../../ui";
import { loadAnswerMarkdown } from "./AnswerText";
import { useChatUi } from "./ChatUi";
import { Composer } from "./Composer";
import { endLabel, explainNotice, limitWords, usageWords } from "./explain";
import { usePageContext } from "./pageContext";
import type { RefTarget } from "./refs";
import { useOpenRef } from "./refs";
import { isOpen, type LiveTurn, type Notice } from "./store";
import { Transcript } from "./Transcript";
import { useChat } from "./useChat";

/** Text with `backtick` spans as code. Our own copy and the server's own sentences only. */
function WithCode({ text }: { text: string }) {
  return <>{text.split("`").map((part, index) => (index % 2 === 1 ? <code key={index}>{part}</code> : part))}</>;
}

function Refusal({ notice, onDismiss, onOpen }: { notice: Notice; onDismiss: () => void; onOpen: ((session: string) => void) | null }) {
  const now = useNow();
  const me = useMe();
  // Re-read after a 429, so it names the limit that was hit.
  const { data: usage } = useQuery(chatUsageQuery);
  const { store, state } = useChat();
  const running = store.runningElsewhere(state.activeId);
  const elsewhere = notice.status === 409 && /another chat/.test(notice.detail);
  return (
    <div role="alert" className="flex items-start gap-1.5 rounded-control border border-line p-2 text-ui">
      <Icon name="warn" className="mt-0.5 shrink-0 text-signal" />
      <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
        <WithCode text={explainNotice(notice, { now, code: usage?.reason_code, admin: me.is_admin })} />
        {elsewhere && (
          <span className="mt-1 block">
            {running && onOpen ? (
              <Button onClick={() => onOpen(running)}>Open the conversation that is still running</Button>
            ) : (
              <span className="text-data text-muted">It is not one this tab started; it may be running in another tab or window. </span>
            )}
          </span>
        )}
      </span>
      <IconButton icon="close" label="Dismiss" onClick={onDismiss} />
    </div>
  );
}

/** The month's chat spend against the allowance, the owner's daily line, and why chat is
 * paused when it is. */
function UsageFooter() {
  const { data } = useQuery(chatUsageQuery);
  const me = useMe();
  const now = useNow();
  if (!data) return null;
  const paused = data.available ? null : limitWords(data.reason_code, me.is_admin, now);
  return (
    <p className="m-0 border-t border-line px-pad py-1.5 text-meta text-muted">
      {usageWords(data)}
      {paused && <span className="text-text"> {paused}</span>}
    </p>
  );
}

/**
 * What to announce when a reply of this tab ends: "Reply finished", or how it ended. Said
 * once per turn; switching conversations announces nothing.
 */
function useEndAnnouncement(id: string | null, last: LiveTurn | undefined): { key: number; text: string } | null {
  const [said, setSaid] = useState<{ key: number; text: string } | null>(null);
  const seen = useRef<{ id: string | null; key: number | undefined; open: boolean }>({ id, key: last?.key, open: last ? isOpen(last) : false });
  useEffect(() => {
    const before = seen.current;
    const open = last ? isOpen(last) : false;
    seen.current = { id, key: last?.key, open };
    if (!last || before.id !== id || before.key !== last.key || !before.open || open) return;
    setSaid({ key: last.key, text: endLabel(last.end) ?? "Reply finished." });
  }, [id, last]);
  return said;
}

/** How often a conversation with a reply being written elsewhere is read again. A test may shorten it. */
export const stillWriting = { pollMs: 3000 };

interface ConversationProps {
  /** Runs after a citation opened something, so a dock that covers the page can close. */
  onNavigate?: (target: RefTarget) => void;
  /** False on the chat page itself: there is no other page on screen to describe. */
  pageContext?: boolean;
  /** False while the dock is closed: it stays mounted, but nothing is re-read for a
   * conversation nobody is looking at. */
  shown?: boolean;
}

/**
 * The open conversation: its transcript, the composer and the spend line. The dock and the
 * /chat page both show this, from the same store, so a reply in flight is the same in both.
 */
export function Conversation({ onNavigate, pageContext = true, shown = true }: ConversationProps) {
  const { store, state } = useChat();
  const ui = useChatUi();
  // Ahead of the first answer, so it does not start as plain text.
  useEffect(() => void loadAnswerMarkdown().catch(() => undefined), []);
  const id = state.activeId;
  const session = useQuery({ ...chatSessionQuery(id ?? ""), enabled: id !== null });
  const live = id ? (state.live[id] ?? []) : [];
  const notice = state.notices[id ?? ""];
  const context = usePageContext(ui.pinned);
  // Stable, so the memoised stored replies keep equal props while a reply streams in.
  const openRef = useStable(useOpenRef(onNavigate));
  const last = live[live.length - 1];
  const busy = store.busy(id);
  const gone = session.error instanceof ApiError && session.error.status === 404;

  // What the server holds is known only from a read made after this tab's last turn closed.
  const current = session.data && !session.isFetching && (!last || (last.closedAt !== null && session.dataUpdatedAt >= last.closedAt));
  const pending = current ? (session.data.pending_launch ?? null) : undefined;

  // Follow the reply while the reader is at the bottom; leave them alone once they scroll up.
  const scroller = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  const length = last ? last.text.length + last.tools.length : 0;
  useEffect(() => {
    const box = scroller.current;
    if (box && follow.current) box.scrollTop = box.scrollHeight;
  }, [length, live.length, session.data?.items?.length]);

  const send = (text: string, sent: ChatContext | undefined, confirmLaunch?: string) => {
    follow.current = true;
    if (sent) ui.clearPinned();
    return store.send(id, { text, context: sent, confirmLaunch });
  };
  const checkSaved = useStable(() => id && void store.reconcile(id));
  // The confirmation is a fixed sentence of ours: no fetched text goes into a message that
  // the server treats as the user's own request.
  const confirmLaunch = useStable((token: string) => void send("Confirmed: queue the research you asked to launch.", undefined, token));
  const announced = useEndAnnouncement(id, last);
  const stored = session.data?.items ?? [];
  // "Still writing": the server holds a reply that is being written and this tab is not the
  // one reading it (another tab, or this page was reloaded mid-reply). Nothing streams here,
  // so the stored conversation is read again every few seconds until the reply is closed.
  // The server says whether a running reply is alive (`ChatMessageOut.alive`, the rule its own
  // sweep uses). Alive: keep re-reading. Not alive: its process went away; the reply is shown
  // as stopped and nothing is re-read (the next message closes it on the server).
  const running = id !== null && !busy ? stored.find((message) => message.role === "assistant" && message.status === "running") : undefined;
  const writingElsewhere = running !== undefined && running.alive;
  useEffect(() => {
    if (!writingElsewhere || id === null || !shown) return;
    // Shown again after a while closed: read at once, then on the interval.
    void store.reread(id);
    const timer = setInterval(() => void store.reread(id), stillWriting.pollMs);
    return () => clearInterval(timer);
  }, [writingElsewhere, id, store, shown]);
  const empty = stored.length === 0 && live.length === 0;

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div
        ref={scroller}
        onScroll={(event) => {
          const box = event.currentTarget;
          follow.current = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
        }}
        className="relative min-h-0 flex-1 overflow-y-auto"
      >
        <div className="mx-auto flex min-h-full w-full max-w-[60rem] flex-col gap-3 p-pad">
        {id !== null && session.isPending && <SkeletonRows rows={4} label="Loading the conversation" />}
        {gone && live.length === 0 && (
          <EmptyState compact title="This conversation no longer exists">
            It may have been deleted in another tab. Start a new one from the conversation menu.
          </EmptyState>
        )}
        {session.error && !gone && live.length === 0 && <ErrorState compact explanation={explainError(session.error, "This conversation")} onRetry={() => void session.refetch()} />}
        {session.data?.truncated && <p className="m-0 text-data text-muted">Older messages of this conversation are not shown here.</p>}
        {empty && (id === null || !session.isPending) && !session.error && (
          <EmptyState compact icon="chat" title="Ask about the fund">
            Answers come from what Sova has stored and cite the rows they read; a citation opens that row. Chat never changes anything itself: it drafts, you confirm.
          </EmptyState>
        )}
        <Transcript
          stored={stored}
          live={live}
          pending={pending}
          onOpen={openRef}
          onCheckSaved={checkSaved}
          onConfirmLaunch={confirmLaunch}
        />
        {notice && <Refusal notice={notice} onDismiss={() => store.dismissNotice(id)} onOpen={(session) => store.select(session)} />}
        </div>
      </div>
      {/* The one live region of the conversation: the end of each reply, said once. */}
      <p role="status" aria-live="polite" className="sr-only">
        {/* A new node per turn, so the same words are announced again for the next reply. */}
        {announced && <span key={announced.key}>{announced.text}</span>}
      </p>
      {writingElsewhere && (
        <p data-writing-elsewhere className="m-0 border-t border-line px-pad py-1 text-data text-muted">
          A reply to this conversation is still being written. A message sent now is refused until it finishes; what you typed is handed back.
        </p>
      )}
      <Composer busy={busy} stopping={last?.end === "stopping"} starting={id === null && busy} empty={empty} context={pageContext ? context : null} focusKey={ui.asked} onSend={(text, sent) => send(text, sent)} onStop={() => id && last && isOpen(last) && store.stop(id)} />
      <UsageFooter />
    </div>
  );
}
