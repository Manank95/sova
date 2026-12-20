import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { chatSessionQuery, chatSessionsQuery, deleteChatSession, MAX_TITLE_CHARS, renameChatSession } from "../../api/chat";
import { ApiError } from "../../api/client";
import type { ChatSessionDetail, ChatSessionOut } from "../../api/types";
import { formatRelative } from "../../lib/format";
import { useNow } from "../../lib/useNow";
import { Button, Dialog, Icon, IconButton, isolate, Menu, MenuItem, MenuNote, MenuSeparator, TextField, Untrusted, useToast } from "../../ui";
import { useMe } from "../MeContext";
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

/** Why a conversation cannot be renamed right now, or null. The server refuses the rename
 * while another person is previewed (chat as a whole is off then; this is the second lock). */
export function renameLockReason(viewingAs: boolean): string | null {
  return viewingAs ? "Renaming is off while you preview another person: the conversations shown are not yours to change. Exit the preview first." : null;
}

/** Why the server refused a rename, in plain words; its own sentence follows as text. */
function renameFailure(error: unknown): string {
  const said = error instanceof Error && error.message ? ` The server said: ${error.message}.` : "";
  if (error instanceof ApiError && error.status === 422) return `The name was not accepted: after the server removes what it does not keep, it must be 1 to ${MAX_TITLE_CHARS} characters.${said}`;
  if (error instanceof ApiError && error.status === 404) return "This conversation no longer exists; it may have been deleted in another tab. Nothing was renamed.";
  if (error instanceof ApiError && error.status === 403) return `Not renamed: chat is not available to this account right now, or another person is being previewed.${said}`;
  if (error instanceof ApiError && error.status === null) return "The Sova API did not answer, so the name was not changed. Try again.";
  return `The conversation was not renamed.${said} Try again.`;
}

/**
 * Renames one conversation (`PATCH /chat/sessions/{id}`). Only the name changes: the messages,
 * the cost and the audit trail are untouched, and the rename itself is not audited. The server
 * trims and cleans the name; the list and the header then show the name it stored.
 */
export function RenameSessionDialog({ session, onClose }: DeleteDialogProps) {
  const client = useQueryClient();
  const me = useMe();
  const toast = useToast();
  const [title, setTitle] = useState(session.title);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const locked = renameLockReason(Boolean(me.viewing_as));
  const trimmed = title.trim();
  // Counted as the server counts: code points, so an emoji is one character, not two.
  const length = [...trimmed].length;
  const over = length > MAX_TITLE_CHARS;
  const ready = !locked && !busy && length > 0 && !over && trimmed !== session.title;
  const save = async () => {
    if (!ready) return;
    setBusy(true);
    setFailure(null);
    try {
      const stored = await renameChatSession(session.id, trimmed);
      // What the server stored, in both places that show a title, without a refetch.
      client.setQueryData<ChatSessionOut[]>(chatSessionsQuery.queryKey, (list) => list?.map((item) => (item.id === stored.id ? { ...item, title: stored.title, updated_at: stored.updated_at } : item)));
      client.setQueryData<ChatSessionDetail>(chatSessionQuery(session.id).queryKey, (detail) => (detail ? { ...detail, title: stored.title } : detail));
      toast(stored.title === trimmed ? `Conversation renamed to ${isolate(stored.title)}.` : `Conversation renamed to ${isolate(stored.title)}: the server kept this much of what you typed.`);
      onClose();
    } catch (error) {
      setFailure(renameFailure(error));
      setBusy(false);
    }
  };
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()} locked={busy} title="Rename this conversation" description="Changes the name shown in your list of conversations. Nothing else about the conversation changes.">
      <form
        className="flex flex-col gap-gap p-pad"
        onSubmit={(event) => {
          event.preventDefault();
          void save();
        }}
      >
        {locked && (
          <p role="note" className="m-0 flex items-start gap-1.5 text-ui">
            <Icon name="eye" className="mt-0.5 shrink-0 text-info" />
            {locked}
          </p>
        )}
        <TextField
          label="Name"
          value={title}
          onChange={setTitle}
          help={over ? `Too long by ${length - MAX_TITLE_CHARS} ${length - MAX_TITLE_CHARS === 1 ? "character" : "characters"}; the limit is ${MAX_TITLE_CHARS}.` : length === 0 ? "A name needs at least one character." : `${length} of ${MAX_TITLE_CHARS} characters.`}
        />
        {failure && (
          <p role="alert" className="m-0 flex items-start gap-1.5 text-ui">
            <Icon name="fault" className="mt-0.5 shrink-0 text-fault" />
            <span className="min-w-0 [overflow-wrap:anywhere]">{failure}</span>
          </p>
        )}
        <div className="flex justify-end gap-2">
          <Button variant="ghost" disabled={busy} onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" disabled={!ready}>
            {busy ? "Saving" : "Save name"}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

/**
 * The dock's header controls: which conversation is open (and a list to switch), a new one,
 * rename, delete, what chat can do.
 */
export function SessionControls({ onLeave }: { onLeave?: () => void }) {
  const { store, state } = useChat();
  const navigate = useNavigate();
  const now = useNow();
  const { data } = useQuery(chatSessionsQuery);
  const [deleting, setDeleting] = useState<ChatSessionOut | null>(null);
  const [renaming, setRenaming] = useState<ChatSessionOut | null>(null);
  const [tools, setTools] = useState(false);
  const me = useMe();
  const renameLock = renameLockReason(Boolean(me.viewing_as));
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
        {active && (
          <MenuItem disabled={renameLock !== null} onSelect={() => setRenaming(active)}>
            Rename this conversation
          </MenuItem>
        )}
        {active && renameLock && <MenuNote>{renameLock}</MenuNote>}
        {active && <MenuItem onSelect={() => setDeleting(active)}>Delete this conversation</MenuItem>}
      </Menu>
      <IconButton icon="info" label="What chat can do" onClick={() => setTools(true)} />
      {tools && <ToolsDialog onClose={() => setTools(false)} />}
      {deleting && <DeleteSessionDialog session={deleting} onClose={() => setDeleting(null)} />}
      {renaming && <RenameSessionDialog session={renaming} onClose={() => setRenaming(null)} />}
    </>
  );
}
