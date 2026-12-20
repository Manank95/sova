import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useRef, useState, type ReactNode } from "react";
import { createMemory, mutate } from "../../api/mutate";
import { memoryScopesQuery } from "../../api/queries";
import type { MemoriesOut, MemoryKind, MemoryOut } from "../../api/types";
import { useOpenRef } from "../../shell/chat/refs";
import { useMe } from "../../shell/MeContext";
import { NoteRow, ProposedNote, useMemoryDialog, type StartDecision } from "../../shell/memory/MemoryItem";
import { chatEnabled } from "../../shell/nav";
import { allowedScope, countAnnouncement, KINDS, MAX_TEXT, MIN_TEXT, reach, scopeOptions } from "../../shell/memory/words";
import { Button, EmptyState, Icon, Segmented, SelectField, useToast } from "../../ui";

const FIELD = "rounded-control border border-line bg-bg p-2 text-ui text-text";

function Section({ title, note, children }: { title: string; note: ReactNode; children: ReactNode }) {
  return (
    <section aria-label={title} className="flex min-w-0 flex-col gap-2">
      <div>
        <h2 className="m-0 text-body font-semibold">{title}</h2>
        <p className="m-0 text-data text-muted">{note}</p>
      </div>
      {children}
    </section>
  );
}

/** The dialogs of a list, each checked against the list as it is now. */
function useListDialog(data: MemoriesOut) {
  const live = new Map(data.items.map((note) => [note.id, note]));
  const liveOf = (id: string) => live.get(id) ?? null;
  return { ...useMemoryDialog(liveOf), liveOf };
}

/** Notes an agent proposed, waiting for a yes or no. */
export function ProposedNotes({ data, readOnly }: { data: MemoriesOut; readOnly: boolean }) {
  const openRef = useOpenRef();
  const me = useMe();
  // Only the owner's chat can propose a note (the tool is admin-only).
  const canAsk = me.is_admin && chatEnabled(me);
  const { start, dialog } = useListDialog(data);
  const waiting = data.items.filter((note) => note.status === "proposed");
  return (
    <Section title="Proposed notes" note="Notes the assistant proposed for Sova's agents. Nothing reads a note until it is accepted; a note can never change limits, allocations, trading or access.">
      {waiting.length === 0 ? (
        <EmptyState compact icon="check" title="No note is waiting">
          {canAsk ? "Ask the assistant in chat to remember something and it proposes a note here. You can also write one yourself under Owner notes." : readOnly ? "Nothing waits for a decision here." : "Write a note yourself under Owner notes."}
        </EmptyState>
      ) : (
        <ul className="m-0 flex max-w-3xl list-none flex-col gap-gap p-0">
          {waiting.map((note) => (
            <li key={note.id}>
              <ProposedNote note={note} onDecide={start} onOpenRef={openRef} readOnly={readOnly} />
            </li>
          ))}
        </ul>
      )}
      {dialog}
    </Section>
  );
}

/** Proposals that were decided: rejected, or accepted as an edited note. */
export function DecidedNotes({ data }: { data: MemoriesOut }) {
  const openRef = useOpenRef();
  const decided = data.items.filter((note) => note.created_by_kind === "agent" && note.status !== "proposed");
  return (
    <Section title="Note proposals" note="Proposed notes you accepted, edited or rejected, newest first. An accepted note is in force under Owner notes.">
      {decided.length === 0 ? (
        <EmptyState compact title="No note proposal has been decided yet">
          Accepted and rejected proposals are listed here with your reason.
        </EmptyState>
      ) : (
        <ul className="m-0 flex max-w-3xl list-none flex-col gap-gap p-0">
          {decided.map((note) => (
            <li key={note.id}>
              <ProposedNote note={note} onOpenRef={openRef} readOnly />
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}

/** Writes a note in force at once. The server refuses what a note can never say (a 422),
 * and the reason is shown under the form in words. */
function NewNote({ onAccept, liveOf, waiting }: { onAccept: StartDecision; liveOf: (id: string) => MemoryOut | null; waiting: readonly MemoryOut[] }) {
  const id = useId();
  const client = useQueryClient();
  const toast = useToast();
  const { data: scopes } = useQuery(memoryScopesQuery);
  const [kind, setKind] = useState<MemoryKind>("preference");
  // Chat by default: a note for every agent, or a named one, reaches calls that are scored.
  const [scope, setScope] = useState("chat");
  // The same words wait in Review as an agent's proposal (409 memory_waiting): that note.
  const [twin, setTwin] = useState<MemoryOut | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  // The same request after a lost answer carries the same key; any edit starts a new one.
  const attempt = useRef<string | null>(null);
  const clean = text.replace(/\s+/g, " ").trim();
  const valid = clean.length >= MIN_TEXT && clean.length <= MAX_TEXT;
  const edit = (apply: () => void) => {
    attempt.current = null;
    setFailure(null);
    setTwin(null);
    apply();
  };
  const submit = async () => {
    if (!valid || busy) return;
    attempt.current ??= crypto.randomUUID();
    setBusy(true);
    setFailure(null);
    try {
      const result = await mutate(client, createMemory({ kind, scope, text: clean, reason: "" }), attempt.current);
      attempt.current = null;
      setText("");
      const twin = result.after && "duplicate_of" in result.after ? liveOf(result.detail) : null;
      if (result.after && "duplicate_of" in result.after && result.after.status === "proposed") {
        // The same words already wait as an agent's proposal: say so, and offer to decide.
        toast("Nothing new was written: the same note is waiting for your review", twin ? { label: "Accept it now", run: () => onAccept("accept", twin) } : undefined);
      } else if (result.after && "duplicate_of" in result.after) {
        toast("Nothing new was written: that note is already in force");
      } else {
        toast(`Note added. Audit entry ${result.audit_id}.`);
      }
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      setFailure(message);
      // The server names the waiting note by the start of its id: offer to decide it here.
      const prefix = /waiting in Review \(([0-9a-f]{8})\)/.exec(message)?.[1];
      setTwin(prefix ? (waiting.find((note) => note.id.startsWith(prefix)) ?? null) : null);
    } finally {
      setBusy(false);
    }
  };
  // The scopes are per caller: one this caller was not given is neither offered nor sent.
  const allowed = allowedScope(scope, scopes);
  if (allowed !== scope) setScope(allowed);
  const kinds = KINDS.map((k) => ({ value: k.value, label: `${k.label}: ${k.hint}` }));
  return (
    <form
      aria-label="Add a note"
      className="flex max-w-3xl flex-col gap-gap rounded-panel border border-line bg-surface p-pad"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <div className="grid grid-cols-1 gap-gap sm:grid-cols-2">
        <SelectField label="Kind" value={kind} onChange={(value) => edit(() => setKind(value as MemoryKind))} options={kinds} />
        <SelectField label="For" value={scope} onChange={(value) => edit(() => setScope(value))} options={scopeOptions(scopes, scope)} />
      </div>
      <p className="m-0 text-data text-muted" aria-live="polite">
        {reach(scope, scopes)}
      </p>
      <label htmlFor={id} className="text-ui font-semibold">
        Note
      </label>
      <textarea id={id} rows={2} maxLength={MAX_TEXT} value={text} onChange={(event) => edit(() => setText(event.target.value))} aria-describedby={`${id}-help`} placeholder="Answer in INR for NSE positions." className={FIELD} />
      {/* The count is announced at thresholds only, not on every keystroke. */}
      <p role="status" aria-live="polite" className="sr-only">
        {countAnnouncement(text)}
      </p>
      <p id={`${id}-help`} className="m-0 text-data text-muted">
        {MAX_TEXT - text.length} of {MAX_TEXT} characters left. A note tells agents how you want things done. It cannot change risk limits, allocations, bounds, promotion, live trading or access, and such a note is refused.
      </p>
      {failure && (
        <p role="alert" className="m-0 flex items-start gap-1.5 text-ui">
          <Icon name="fault" className="mt-0.5 shrink-0 text-fault" />
          <span className="min-w-0 [overflow-wrap:anywhere]">{failure}</span>
        </p>
      )}
      {twin && (
        <div>
          <Button onClick={() => onAccept("accept", twin)}>Review the waiting note</Button>
        </div>
      )}
      <div>
        <Button type="submit" variant="primary" disabled={!valid || busy}>
          {busy ? "Saving" : "Add note"}
        </Button>
      </div>
    </form>
  );
}

type View = "active" | "deleted";

/** Every note in force, grouped by kind, and the deleted ones with a restore. */
export function OwnerNotes({ data, readOnly }: { data: MemoriesOut; readOnly: boolean }) {
  const [view, setView] = useState<View>("active");
  const { start, dialog, liveOf } = useListDialog(data);
  const active = data.items.filter((note) => note.status === "active");
  const deleted = data.items.filter((note) => note.status === "deleted");
  const groups = KINDS.map((kind) => ({ ...kind, notes: active.filter((note) => note.kind === kind.value) })).filter((group) => group.notes.length > 0);
  const row = (note: MemoryOut) => <NoteRow key={note.id} note={note} onDecide={start} readOnly={readOnly} />;
  return (
    <Section
      title="Owner notes"
      note={`The agents a note is for read it with every call, newest first, up to ${data.block_max_chars.toLocaleString()} characters of notes at a time. Notes describe how you want things done; they never change limits, allocations, trading or access.`}
    >
      {!readOnly && <NewNote onAccept={start} liveOf={liveOf} waiting={data.items.filter((note) => note.status === "proposed")} />}
      <div>
        <Segmented<View>
          label="Which notes"
          value={view}
          onChange={setView}
          options={[
            { value: "active", label: `In force (${active.length})` },
            { value: "deleted", label: `Deleted (${deleted.length})` },
          ]}
        />
      </div>
      {view === "active" &&
        (groups.length === 0 ? (
          <EmptyState compact title="No note is in force">
            {readOnly ? "This person has no note in force." : "Add one above, or accept one an agent proposed."}
          </EmptyState>
        ) : (
          groups.map((group) => (
            <section key={group.value} aria-label={group.plural} className="max-w-3xl">
              <h3 className="m-0 text-ui font-semibold">
                {group.plural} <span className="font-normal text-muted">({group.notes.length})</span>
              </h3>
              <ul className="m-0 list-none p-0">{group.notes.map(row)}</ul>
            </section>
          ))
        ))}
      {view === "deleted" &&
        (deleted.length === 0 ? (
          <EmptyState compact title="No deleted note">
            A deleted note is kept here and can be restored; no agent is shown it meanwhile.
          </EmptyState>
        ) : (
          <ul aria-label="Deleted notes" className="m-0 max-w-3xl list-none p-0">
            {deleted.map(row)}
          </ul>
        ))}
      {dialog}
    </Section>
  );
}
