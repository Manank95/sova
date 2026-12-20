import { useQuery } from "@tanstack/react-query";
import { useEffect, useId, useState } from "react";
import { acceptMemory, editMemory, rejectMemory } from "../../api/mutate";
import { memoryScopesQuery } from "../../api/queries";
import type { MemoryKind, MemoryOut, MutationResult } from "../../api/types";
import { ConfirmDialog, SelectField, Untrusted } from "../../ui";
import { useControl } from "../controls";
import { allowedScope, changedSince, countAnnouncement, KINDS, kindLabel, MAX_TEXT, MIN_TEXT, reach, scopeOptions } from "./words";

export type MemoryDecision = "accept" | "edit" | "reject";

interface MemoryDialogProps {
  decision: MemoryDecision;
  /** The note as the screen showed it when the button was pressed (lessons/0028). */
  note: MemoryOut;
  /** The same note as the list holds it now; null once it is gone. */
  live: MemoryOut | null;
  onClose: () => void;
}

const FIELD = "rounded-control border border-line bg-bg p-2 text-ui text-text";

/** The note's text, kind and scope as editable fields, started from what the dialog opened on. */
function NoteFields({ text, kind, scope, onText, onKind, onScope }: { text: string; kind: MemoryKind; scope: string; onText: (v: string) => void; onKind: (v: MemoryKind) => void; onScope: (v: string) => void }) {
  const id = useId();
  const { data: scopes } = useQuery(memoryScopesQuery);
  const left = MAX_TEXT - text.length;
  // A scope this caller was not given (the list is per caller) is neither offered nor kept.
  const allowed = allowedScope(scope, scopes);
  useEffect(() => {
    if (allowed !== scope) onScope(allowed);
  }, [allowed, scope, onScope]);
  return (
    <>
      <label htmlFor={id} className="text-ui font-semibold">
        Note
      </label>
      <textarea id={id} rows={3} maxLength={MAX_TEXT} value={text} onChange={(event) => onText(event.target.value)} aria-describedby={`${id}-count`} className={FIELD} />
      <p id={`${id}-count`} className="m-0 text-data text-muted">
        {text.trim().length < MIN_TEXT ? `At least ${MIN_TEXT} characters.` : `${left} of ${MAX_TEXT} characters left.`} One line of plain text: line breaks are joined.
      </p>
      {/* The count is announced at thresholds only, not on every keystroke. */}
      <p role="status" aria-live="polite" className="sr-only">
        {countAnnouncement(text)}
      </p>
      <div className="grid grid-cols-1 gap-gap sm:grid-cols-2">
        <SelectField label="Kind" value={kind} onChange={(value) => onKind(value as MemoryKind)} options={KINDS.map((k) => ({ value: k.value, label: k.label }))} />
        <SelectField label="For" value={scope} onChange={onScope} options={scopeOptions(scopes, scope)} />
      </div>
      <p className="m-0 text-data text-muted" aria-live="polite">
        {reach(scope, scopes)}
      </p>
    </>
  );
}

function useNoteFields(note: MemoryOut) {
  const [text, setText] = useState(note.text);
  const [kind, setKind] = useState<MemoryKind>(note.kind);
  const [scope, setScope] = useState(note.scope);
  const clean = text.replace(/\s+/g, " ").trim();
  const reworded = clean !== note.text;
  const changed = reworded || kind !== note.kind || scope !== note.scope;
  return { text, kind, scope, clean, reworded, changed, valid: clean.length >= MIN_TEXT && clean.length <= MAX_TEXT, fields: { text, kind, scope, onText: setText, onKind: setKind, onScope: setScope } };
}

const savedAs = (verb: string) => (result: MutationResult) => (result.after && "duplicate_of" in result.after ? "That note already exists; nothing new was written" : verb);

function AcceptDialog({ note, live, onClose }: Omit<MemoryDialogProps, "decision">) {
  const control = useControl();
  const form = useNoteFields(note);
  return (
    <ConfirmDialog
      open
      onOpenChange={(open) => !open && onClose()}
      title={`Accept a proposed ${kindLabel(note.kind).toLowerCase()}`}
      description="Once accepted, the agents it is for read it with every call, as a note. It never changes limits, allocations, trading or access."
      confirmLabel={form.reworded ? "Accept my edit" : form.changed ? "Accept with these changes" : "Accept note"}
      ready={form.valid}
      stale={changedSince(note, live)}
      onConfirm={(reason, attemptKey) =>
        control(
          acceptMemory(note.id, { reason, ...(form.clean !== note.text ? { text: form.clean } : {}), ...(form.kind !== note.kind ? { kind: form.kind } : {}), ...(form.scope !== note.scope ? { scope: form.scope } : {}) }),
          attemptKey,
          () =>
            form.reworded
              ? "Your edited note is in force; the proposal is kept in the history"
              : form.changed
                ? "Note accepted with your changes: it is in force, still the assistant's words"
                : "Note accepted: it is in force",
        )
      }
    >
      <div className="rounded-control border border-line p-2">
        <p className="m-0 text-data text-muted">As proposed (model-written, shown as text)</p>
        <p className="m-0 text-ui [overflow-wrap:anywhere]">
          <Untrusted>{note.text}</Untrusted>
        </p>
      </div>
      <NoteFields {...form.fields} />
      <p className="m-0 text-data text-muted">
        Edit the words and the note in force is your own text; change only its kind or who it is for and it stays the assistant's words, accepted by you. Either way the proposal is kept in the history.
      </p>
    </ConfirmDialog>
  );
}

function EditDialog({ note, live, onClose }: Omit<MemoryDialogProps, "decision">) {
  const control = useControl();
  const form = useNoteFields(note);
  return (
    <ConfirmDialog
      open
      onOpenChange={(open) => !open && onClose()}
      title={`Edit a ${kindLabel(note.kind).toLowerCase()}`}
      description="An edit is a new note that replaces this one from now on. The old text stays in the history and is no longer shown to agents."
      confirmLabel="Save as a new version"
      ready={form.valid && form.changed}
      stale={changedSince(note, live)}
      onConfirm={(reason, attemptKey) =>
        control(editMemory(note.id, { text: form.clean, kind: form.kind, scope: form.scope, reason }), attemptKey, savedAs("Note saved; the earlier version is in the history"))
      }
    >
      <NoteFields {...form.fields} />
    </ConfirmDialog>
  );
}

function RejectDialog({ note, live, onClose }: Omit<MemoryDialogProps, "decision">) {
  const control = useControl();
  return (
    <ConfirmDialog
      open
      onOpenChange={(open) => !open && onClose()}
      title="Reject this proposed note"
      description="It is marked rejected with your reason and no agent ever reads it. Nothing else changes."
      confirmLabel="Reject note"
      stale={changedSince(note, live)}
      onConfirm={(reason, attemptKey) => control(rejectMemory(note.id, reason), attemptKey, () => "Note rejected; no agent reads it")}
    >
      <p className="m-0 text-ui [overflow-wrap:anywhere]">
        <Untrusted>{note.text}</Untrusted>
      </p>
    </ConfirmDialog>
  );
}

/** Accept, edit or reject one note. Its own chunk: fetched when a decision is first opened. */
export default function MemoryDialog({ decision, ...rest }: MemoryDialogProps) {
  if (decision === "accept") return <AcceptDialog {...rest} />;
  if (decision === "edit") return <EditDialog {...rest} />;
  return <RejectDialog {...rest} />;
}
