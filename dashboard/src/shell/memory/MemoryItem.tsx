import { useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { lazy, Suspense, useState } from "react";
import { deleteMemory, mutate, restoreMemory } from "../../api/mutate";
import type { ChatRef, MemoryOut } from "../../api/types";
import { formatDate, formatStamp } from "../../lib/format";
import { Badge, Button, Icon, Untrusted, useToast } from "../../ui";
import { RefList } from "../chat/refs";
import type { MemoryDecision } from "./MemoryDialogs";
import { kindLabel, origin, STATUS } from "./words";

const MemoryDialog = lazy(() => import("./MemoryDialogs"));

export type StartDecision = (decision: MemoryDecision, note: MemoryOut) => void;

/**
 * Opens one decision dialog on a snapshot of the note, and renders it while open. `liveOf`
 * finds the same note as the list holds it now. Held by the list rather than the row: a note
 * decided elsewhere leaves the list, and the open dialog must stay to say so.
 */
export function useMemoryDialog(liveOf: (id: string) => MemoryOut | null) {
  const [open, setOpen] = useState<{ decision: MemoryDecision; note: MemoryOut } | null>(null);
  const dialog = open && (
    <Suspense fallback={null}>
      <MemoryDialog decision={open.decision} note={open.note} live={liveOf(open.note.id)} onClose={() => setOpen(null)} />
    </Suspense>
  );
  const start: StartDecision = (decision, note) => setOpen({ decision, note });
  return { start, dialog };
}

/** Why a note the server would refuse now cannot be accepted or restored, in words. */
function Refused({ note }: { note: MemoryOut }) {
  if (!note.refused) return null;
  return (
    <p role="note" className="m-0 flex items-start gap-1.5 text-ui">
      <Icon name="warn" className="mt-0.5 shrink-0 text-signal" />
      <span className="min-w-0 [overflow-wrap:anywhere]">
        The content rule refuses this note as it stands, so no agent is shown it.{" "}
        {note.status === "proposed" ? "Reject it, or accept an edited text." : note.status === "deleted" ? "It cannot be restored as it is; write a new note instead." : "Edit it or delete it."}
      </span>
    </p>
  );
}

function Provenance({ note, showChat }: { note: MemoryOut; showChat: boolean }) {
  return (
    <p className="m-0 text-data text-muted">
      {origin(note)}
      {showChat && note.chat_session_id && (
        <>
          {" ("}
          <Link to="/chat" search={{ session: note.chat_session_id }} className="underline underline-offset-2 hover:text-text">
            the chat
          </Link>
          {")"}
        </>
      )}
      , {formatStamp(note.created_at)}
      {note.decided_at && note.status !== "proposed" && note.created_by_kind === "agent" && `. ${STATUS[note.status]} ${formatStamp(note.decided_at)}`}.
    </p>
  );
}

interface ProposedNoteProps {
  note: MemoryOut;
  /** Opens a decision dialog (the list's); without it the card holds its own. */
  onDecide?: StartDecision;
  onOpenRef: (ref: ChatRef) => void;
  /** Read-only: an admin previewing someone sees the note and no buttons. */
  readOnly?: boolean;
  showChat?: boolean;
  /** A chat card: shorter, no evidence list. */
  compact?: boolean;
}

/**
 * A note an agent proposed: what would be remembered, for which agents, who proposed it and
 * why, and the two decisions. Neither button acts: each opens a dialog that asks for the
 * owner's reason, working from the note as it was when the button was pressed.
 */
export function ProposedNote({ note, onDecide, onOpenRef, readOnly = false, showChat = true, compact = false }: ProposedNoteProps) {
  const own = useMemoryDialog(() => note);
  const start = onDecide ?? own.start;
  const dialog = onDecide ? null : own.dialog;
  const open = note.status === "proposed";
  return (
    <article data-memory={note.id} className="flex min-w-0 flex-col gap-3 rounded-panel border border-line bg-surface p-pad">
      <header className="flex flex-wrap items-start gap-x-2 gap-y-1">
        <Icon name="review" className="mt-0.5 shrink-0 text-muted" />
        <h3 className="m-0 min-w-0 flex-1 basis-40 text-ui font-semibold">
          Remember a {kindLabel(note.kind).toLowerCase()} for {note.scope === "all" ? "every agent" : <Untrusted>{note.scope_label}</Untrusted>}
        </h3>
        {note.refused && open ? <Badge tone="signal">Refused now</Badge> : <Badge>{STATUS[note.status]}</Badge>}
      </header>
      <div className="rounded-control border border-line bg-bg px-3 py-2">
        <p className="m-0 mb-0.5 text-data text-muted">{note.created_by_kind === "agent" ? "What would be remembered (model-written, shown as text)" : "What is remembered (written by you)"}</p>
        <p className="m-0 text-ui [overflow-wrap:anywhere]">
          <Untrusted>{note.text}</Untrusted>
        </p>
      </div>
      {note.reason && !compact && (
        <div>
          <p className="m-0 text-data text-muted">The assistant's reason (model-written)</p>
          <p className="m-0 text-ui [overflow-wrap:anywhere]">
            <Untrusted>{note.reason}</Untrusted>
          </p>
        </div>
      )}
      {!compact && (note.evidence ?? []).length > 0 && (
        <div>
          <p className="m-0 mb-0.5 text-data text-muted">About</p>
          <RefList refs={note.evidence ?? []} onOpen={onOpenRef} label="Evidence" />
        </div>
      )}
      <Provenance note={note} showChat={showChat} />
      {note.decision_reason && (
        <p className="m-0 text-data [overflow-wrap:anywhere]">
          <span className="text-muted">Your reason: </span>
          <Untrusted>{note.decision_reason}</Untrusted>
        </p>
      )}
      {open && <Refused note={note} />}
      {open && !readOnly && (
        <div className="flex flex-wrap gap-2">
          <Button variant="primary" onClick={() => start("accept", note)}>
            Review and accept
          </Button>
          <Button onClick={() => start("reject", note)}>Reject</Button>
        </div>
      )}
      {dialog}
    </article>
  );
}

interface NoteRowProps {
  note: MemoryOut;
  onDecide: StartDecision;
  readOnly?: boolean;
}

/** One note in force or deleted: its text, who it is for, where it came from, and its controls. */
export function NoteRow({ note, onDecide: start, readOnly = false }: NoteRowProps) {
  const client = useQueryClient();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  // A delete or restore that failed stays on the row until the next attempt: a toast is gone
  // in seconds, and the note is still as it was.
  const [failure, setFailure] = useState<string | null>(null);
  // One key per press: a delete and the restore that undoes it are two different requests.
  const run = async (request: Parameters<typeof mutate>[1], done: string, failed: string, undo?: () => void) => {
    setBusy(true);
    setFailure(null);
    try {
      await mutate(client, request, crypto.randomUUID());
      toast(done, undo ? { label: "Undo", run: undo } : undefined);
    } catch (error) {
      const words = `${failed} ${error instanceof Error ? error.message : String(error)}`;
      // On the row, where it stays; and as a toast, for an Undo pressed after the row left the list.
      setFailure(words);
      toast(words);
    } finally {
      setBusy(false);
    }
  };
  const restore = () => void run(restoreMemory(note.id), "Note restored; agents see it again", "The note was not restored.");
  const remove = () => void run(deleteMemory(note.id), "Note deleted; no agent is shown it", "The note was not deleted.", restore);
  return (
    <li data-memory={note.id} className="flex min-w-0 flex-col gap-1.5 border-b border-line px-pad py-item last:border-b-0">
      <p className="m-0 text-ui [overflow-wrap:anywhere]">
        <Untrusted>{note.text}</Untrusted>
      </p>
      <p className="m-0 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-data text-muted">
        <span>
          For <Untrusted>{note.scope === "all" ? "every agent" : note.scope_label}</Untrusted>
        </span>
        <span aria-hidden="true">·</span>
        <span>{note.status === "deleted" && note.deleted_at ? `deleted ${formatDate(note.deleted_at)}` : `since ${formatDate(note.decided_at ?? note.created_at)}`}</span>
        <span aria-hidden="true">·</span>
        <span>{origin(note)}</span>
      </p>
      {(note.status === "active" || note.status === "deleted") && <Refused note={note} />}
      {failure && (
        <p role="alert" className="m-0 flex items-start gap-1.5 text-ui">
          <Icon name="fault" className="mt-0.5 shrink-0 text-fault" />
          <span className="min-w-0 [overflow-wrap:anywhere]">{failure}</span>
        </p>
      )}
      {!readOnly && (
        <div className="flex flex-wrap gap-2">
          {note.status === "active" && (
            <>
              <Button disabled={busy} onClick={() => start("edit", note)}>
                Edit
              </Button>
              <Button variant="ghost" disabled={busy} onClick={remove}>
                Delete
              </Button>
            </>
          )}
          {note.status === "deleted" && (
            <Button disabled={busy || Boolean(note.refused)} onClick={restore}>
              Restore
            </Button>
          )}
        </div>
      )}
    </li>
  );
}
