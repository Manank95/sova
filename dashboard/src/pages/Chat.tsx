import { useQuery } from "@tanstack/react-query";
import { getRouteApi, Link } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { chatSessionsQuery } from "../api/chat";
import { explainError } from "../api/errors";
import type { ChatSessionOut } from "../api/types";
import { formatStamp } from "../lib/format";
import { useChatUi } from "../shell/chat/ChatUi";
import { Conversation } from "../shell/chat/Conversation";
import { DeleteSessionDialog, RenameSessionDialog, renameLockReason, sessionTitle } from "../shell/chat/SessionControls";
import { useChat } from "../shell/chat/useChat";
import { useMe } from "../shell/MeContext";
import { Button, cx, EmptyState, ErrorState, IconButton, PageHeader, SkeletonRows, Untrusted } from "../ui";

const route = getRouteApi("/chat");

function History({ current }: { current: string | null }) {
  const navigate = route.useNavigate();
  const { store } = useChat();
  const { data, error, isPending, refetch } = useQuery(chatSessionsQuery);
  const me = useMe();
  const [deleting, setDeleting] = useState<ChatSessionOut | null>(null);
  const [renaming, setRenaming] = useState<ChatSessionOut | null>(null);
  const renameLock = renameLockReason(Boolean(me.viewing_as));
  return (
    <section aria-label="Conversations" className="flex min-h-0 min-w-0 flex-col gap-2">
      <Button
        icon="plus"
        className="self-start"
        onClick={() => {
          store.select(null);
          void navigate({ search: { session: "new" } });
        }}
      >
        New conversation
      </Button>
      {isPending && <SkeletonRows rows={5} label="Loading your conversations" />}
      {error && <ErrorState compact explanation={explainError(error, "Your conversations")} onRetry={() => void refetch()} />}
      {data && data.length === 0 && (
        <EmptyState compact title="No conversations yet">
          Each conversation you start, here or in the dock, is kept in this list until you delete it.
        </EmptyState>
      )}
      <ul className="relative m-0 flex min-h-0 list-none flex-col divide-y divide-line overflow-y-auto border-y border-line p-0 empty:hidden">
        {(data ?? []).map((session) => (
          <li key={session.id} className={cx("group relative flex items-center border-l-2 border-l-transparent hover:bg-raised", session.id === current && "border-l-text bg-raised")}>
            <Link to="/chat" search={{ session: session.id }} aria-current={session.id === current ? "true" : undefined} className="flex min-w-0 flex-1 flex-col px-2.5 py-2">
              <Untrusted className="truncate text-ui">{sessionTitle(session)}</Untrusted>
              <span className="text-meta text-muted">
                {formatStamp(session.updated_at)}, {session.messages ?? 0} {session.messages === 1 ? "message" : "messages"}
                {session.pending_launch && ", a research launch waits for confirmation"}
                {!session.actions_enabled && ", read only"}
              </span>
            </Link>
            {/* Always there for touch and the keyboard; a mouse sees them on the row it is on. */}
            <span className="flex shrink-0 items-center pr-1 [@media(hover:hover)]:absolute [@media(hover:hover)]:inset-y-0 [@media(hover:hover)]:right-0 [@media(hover:hover)]:bg-raised [@media(hover:hover)]:opacity-0 [@media(hover:hover)]:group-focus-within:opacity-100 [@media(hover:hover)]:group-hover:opacity-100">
              <button
                type="button"
                disabled={renameLock !== null}
                title={renameLock ?? undefined}
                aria-label={`Rename the conversation ${sessionTitle(session)}`}
                onClick={() => setRenaming(session)}
                className="inline-flex h-control items-center rounded-control px-1.5 text-data text-muted hover:text-text disabled:opacity-50"
              >
                Rename
              </button>
              <IconButton icon="close" label={`Delete the conversation ${sessionTitle(session)}`} onClick={() => setDeleting(session)} />
            </span>
          </li>
        ))}
      </ul>
      {deleting && <DeleteSessionDialog session={deleting} onClose={() => setDeleting(null)} />}
      {renaming && <RenameSessionDialog session={renaming} onClose={() => setRenaming(null)} />}
    </section>
  );
}

/**
 * Chat history: every conversation of the viewer, and the open one in full. The address names
 * the conversation (`?session=`), so a link from Review opens the chat that drafted a proposal.
 */
export default function Chat() {
  const me = useMe();
  const chat = useChatUi();
  const { store, state } = useChat();
  const { session } = route.useSearch();
  useEffect(() => {
    if (!chat.available || !session) return;
    store.select(session === "new" ? null : session);
  }, [chat.available, session, store]);

  if (!chat.available) {
    return me.viewing_as ? (
      <EmptyState icon="chat" title="Chat is not available while previewing another person">
        A conversation belongs to the person who has it, so it cannot be opened or continued from a preview. Exit the preview to use your own chat.
      </EmptyState>
    ) : (
      <EmptyState icon="lock" title="Chat is not part of your plan">
        Chat spends on a model for every message, so the owner switches it on per person with a monthly allowance, with the sova users access command (in a terminal).
      </EmptyState>
    );
  }
  const opened = session !== undefined;
  return (
    <div className="flex h-full min-h-0 flex-col gap-gap p-pad">
      <PageHeader title="Chat" />
      <div className="grid min-h-0 flex-1 gap-gap lg:grid-cols-[19rem_minmax(0,1fr)]">
        <div className={cx("min-h-0", opened && "hidden lg:block")}>
          <History current={state.activeId} />
        </div>
        <section aria-label="Conversation" className={cx("min-h-0 min-w-0 flex-col rounded-panel border border-line bg-surface", opened ? "flex" : "hidden lg:flex")}>
          <p className="m-0 border-b border-line px-pad py-1 text-data lg:hidden">
            <Link to="/chat" search={{}} className="underline underline-offset-2">
              All conversations
            </Link>
          </p>
          <Conversation pageContext={false} />
        </section>
      </div>
    </div>
  );
}
