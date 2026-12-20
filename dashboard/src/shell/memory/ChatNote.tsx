import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { memoriesQuery } from "../../api/queries";
import type { ChatRef, MemoryOut } from "../../api/types";
import { Icon, isolate, Untrusted } from "../../ui";
import { useMe } from "../MeContext";
import { ProposedNote, useMemoryDialog } from "./MemoryItem";

/** The viewer's notes, read only when memory is on their plan and they act as themselves. */
function useNotes(wanted: boolean) {
  const me = useMe();
  return useQuery({ ...memoriesQuery, enabled: wanted && me.memory === true && !me.viewing_as });
}

/**
 * The note a chat turn proposed, as a card: what would be remembered, for whom, and "Review
 * and accept", which opens the accept dialog here. The card is built from the stored note,
 * never from the model's words in the stream.
 */
export function ChatNote({ id, onOpen }: { id: string; onOpen: (ref: ChatRef) => void }) {
  const me = useMe();
  const { data, isPending } = useNotes(true);
  if (me.memory !== true || me.viewing_as) return null;
  const note = data?.items.find((item) => item.id === id);
  if (note) return <ChatCard note={note} notes={data?.items ?? []} onOpen={onOpen} />;
  return (
    <div data-note className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-control border border-line bg-raised px-2 py-1 text-data">
      <Icon name="info" size={14} className="shrink-0 text-info" />
      <span className="min-w-0 flex-1 basis-40">{isPending ? "Loading the proposed note" : "A note was proposed"}. Nothing reads it until you accept it.</span>
      <Link to="/review" className="text-accent underline underline-offset-2">
        Open Review
      </Link>
    </div>
  );
}

/** The card and its dialog, the dialog checked against the notes as the list holds them now. */
function ChatCard({ note, notes, onOpen }: { note: MemoryOut; notes: readonly MemoryOut[]; onOpen: (ref: ChatRef) => void }) {
  const { start, dialog } = useMemoryDialog((id) => notes.find((item) => item.id === id) ?? null);
  return (
    <>
      <ProposedNote note={note} onDecide={start} onOpenRef={onOpen} showChat={false} compact />
      {dialog}
    </>
  );
}

const CLIP = 70;
const clip = (text: string) => (text.length > CLIP ? `${text.slice(0, CLIP - 1)}\u2026` : text);

/**
 * "Saw 2 owner notes: …" on a turn's usage line: the notes its model calls were shown
 * (`memory_ids` on the turn's agent run). Inline text, for the end of that line.
 */
export function SawNotes({ ids }: { ids: readonly string[] }) {
  const { data } = useNotes(ids.length > 0);
  if (ids.length === 0) return null;
  const found = ids.map((id) => data?.items.find((item) => item.id === id)).filter((note) => note !== undefined);
  const count = `${ids.length} owner ${ids.length === 1 ? "note" : "notes"}`;
  if (found.length === 0) return <span data-saw-notes>; this call saw {count}</span>;
  return (
    <span data-saw-notes title={found.map((note) => isolate(note.text)).join("\n")}>
      ; this call saw {count}:{" "}
      {found.map((note, index) => (
        <span key={note.id}>
          {index > 0 && "; "}
          {"\u201c"}
          <Untrusted>{clip(note.text)}</Untrusted>
          {"\u201d"}
        </span>
      ))}
    </span>
  );
}
