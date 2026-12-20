import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { chatSessionsQuery, deleteChatSession } from "../../api/chat";
import type { ChatSessionOut } from "../../api/types";
import { formatRelative } from "../../lib/format";
import { useNow } from "../../lib/useNow";
import { Button, Dialog, Icon, IconButton, Menu, MenuItem, MenuNote, MenuSeparator, Untrusted, useToast } from "../../ui";
import { ToolsDialog } from "./ToolsDialog";
import { useChat } from "./useChat";

/** A conversation's name: its first message, cut by the server; a new one has none yet. */
export const sessionTitle = (session: Pick<ChatSessionOut, "title"> | undefined): string => session?.title || "New conversation";

const LISTED = 12;

interface DeleteDialogProps {
  session: ChatSessionOut;
  onClose: () => void;
}

/** Deleting takes a confirmation but no reason: the API records who and when, nothing else. */
export function DeleteSessionDialog({ session, onClose }: DeleteDialogProps) {
  const client = useQueryClient();
  const { store } = useChat();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const remove = async () => {
    setBusy(true);
    setFailure(null);
    try {
      const result = await deleteChatSession(session.id);
      store.forget(session.id);
      void client.invalidateQueries({ queryKey: chatSessionsQuery.queryKey });
      toast(`Conversation deleted. Audit entry ${result.audit_id}.`);
      onClose();
    } catch (error) {
      setFailure(`The conversation was not deleted: ${error instanceof Error ? error.message : String(error)}. Try again.`);
      setBusy(false);
    }
  };
  return (
    <Dialog
      open
      onOpenChange={(open) => !open && onClose()}
      locked={busy}
      title="Delete this conversation"
      description="It leaves your history and can no longer be opened. A reply still being written stops at its next step. What the conversation cost stays in the cost ledger, and the deletion is recorded in the audit log."
    >
      <div className="flex flex-col gap-gap p-pad">
        <p className="m-0 text-ui font-semibold [overflow-wrap:anywhere]">
          <Untrusted>{sessionTitle(session)}</Untrusted>
        </p>
        {failure && (
          <p role="alert" className="m-0 flex items-start gap-1.5 text-ui">
            <Icon name="fault" className="mt-0.5 shrink-0 text-fault" />
            {failure}
          </p>
        )}
        <div className="flex justify-end gap-2">
          <Button variant="ghost" disabled={busy} onClick={onClose}>
            Cancel
          </Button>
          <Button variant="danger" disabled={busy} onClick={() => void remove()}>
            {busy ? "Working" : "Delete conversation"}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

/**
 * The dock's header controls: which conversation is open (and a list to switch), a new one,
 * delete, what chat can do. Conversations cannot be renamed: the API has no such call.
 */
export function SessionControls({ onLeave }: { onLeave?: () => void }) {
  const { store, state } = useChat();
  const navigate = useNavigate();
  const now = useNow();
  const { data } = useQuery(chatSessionsQuery);
  const [deleting, setDeleting] = useState<ChatSessionOut | null>(null);
  const [tools, setTools] = useState(false);
  const sessions = data ?? [];
  const active = sessions.find((session) => session.id === state.activeId);
  return (
    <>
      <Menu
        trigger={
          <button type="button" aria-label={`Conversation: ${sessionTitle(active)}. Switch conversation`} className="flex h-control min-w-0 flex-1 items-center gap-1 rounded-control px-1.5 text-left text-ui hover:bg-raised">
            <Untrusted className="min-w-0 truncate">{sessionTitle(active)}</Untrusted>
            <Icon name="chevronDown" size={14} className="shrink-0 text-muted" />
          </button>
        }
      >
        <MenuItem onSelect={() => store.select(null)}>New conversation</MenuItem>
        <MenuSeparator />
        {sessions.length === 0 && <MenuNote>No earlier conversations</MenuNote>}
        {sessions.slice(0, LISTED).map((session) => (
          <MenuItem key={session.id} onSelect={() => store.select(session.id)}>
            <span className="flex min-w-0 max-w-72 flex-col">
              <Untrusted className="truncate">{sessionTitle(session)}</Untrusted>
              <span className="font-data text-data text-muted">
                {formatRelative(session.updated_at, now)}, {session.messages ?? 0} messages
              </span>
            </span>
          </MenuItem>
        ))}
        <MenuSeparator />
        <MenuItem
          onSelect={() => {
            void navigate({ to: "/chat", search: {} });
            onLeave?.();
          }}
        >
          All conversations
        </MenuItem>
        {active && <MenuItem onSelect={() => setDeleting(active)}>Delete this conversation</MenuItem>}
      </Menu>
      <IconButton icon="info" label="What chat can do" onClick={() => setTools(true)} />
      {tools && <ToolsDialog onClose={() => setTools(false)} />}
      {deleting && <DeleteSessionDialog session={deleting} onClose={() => setDeleting(null)} />}
    </>
  );
}
