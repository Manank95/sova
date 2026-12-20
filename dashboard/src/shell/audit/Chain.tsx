import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { ApiError } from "../../api/client";
import { explainError } from "../../api/errors";
import { auditChainQuery } from "../../api/queries";
import type { ChainOwnerNote } from "../../api/types";
import { formatDate } from "../../lib/format";
import { EmptyState, ErrorState, SkeletonRows, Untrusted } from "../../ui";
import { useMe } from "../MeContext";
import { NOUN, type ChainRef } from "./chainRef";
import { ChainSteps } from "./ChainSteps";
import { EventMore } from "./EventMore";
import { PredictionMore } from "./PredictionMore";

/** A call or an event has more to say than its chain row: its own detail, shown in its step. */
function useDetail(target: ChainRef): ReactNode {
  const me = useMe();
  if (target.kind === "prediction" && me.sections.includes("calls")) return <PredictionMore id={target.id} />;
  if (target.kind === "event" && me.sections.includes("news")) return <EventMore id={target.id} />;
  return null;
}

/** The viewer's own notes the model calls behind this chain were shown (M4). The server
 * sends them only to the notes' owner. A note's text may be model-written: text only. */
function OwnerNotes({ notes }: { notes: readonly ChainOwnerNote[] }) {
  if (notes.length === 0) return null;
  const unique = [...new Map(notes.map((note) => [note.id, note])).values()];
  return (
    <section aria-label="Owner notes this call saw" className="mt-4 border-t border-line pt-2">
      <h3 className="m-0 text-ui font-semibold">This call saw owner notes</h3>
      <p className="m-0 text-data text-muted">The model call that made it was shown these notes of yours, as notes. They never change limits, allocations or trading.</p>
      <ul className="m-0 mt-1 flex list-none flex-col gap-1 p-0 text-ui">
        {unique.map((note) => (
          <li key={note.id} className="[overflow-wrap:anywhere]">
            <Untrusted>{note.text}</Untrusted>
            <span className="text-data text-muted">
              {" "}
              ({note.kind}, for {note.scope === "all" ? "every agent" : <Untrusted>{note.scope_label || note.scope}</Untrusted>}
              {note.status === "deleted" && `; deleted${note.status_since ? ` ${formatDate(note.status_since)}` : ""}`}
              {note.status === "superseded" && `; replaced${note.status_since ? ` ${formatDate(note.status_since)}` : ""}`})
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** The drawer's body: loads one chain and draws it. Its own chunk, fetched on first open. */
export default function Chain({ target }: { target: ChainRef }) {
  const noun = Object.hasOwn(NOUN, target.kind) ? NOUN[target.kind]! : "row";
  // A call's chain is served with the calls section and an event's with news; the hops the
  // viewer's sections do not cover come back empty and named in `withheld`, and the steps
  // mark them as not part of the access.
  const me = useMe();
  const detail = useDetail(target);
  // The section the server asks for: news for an event, calls for a call, positions for the
  // trading rows. Without it nothing is requested and the drawer says so.
  const needs = target.kind === "event" ? "news" : target.kind === "prediction" ? "calls" : "positions";
  const allowed = me.sections.includes(needs);
  const { data, error, isPending, refetch } = useQuery({ ...auditChainQuery(target.kind, target.id), enabled: allowed });
  if (!allowed) {
    return (
      <EmptyState compact icon="lock" title={`This ${noun} is not part of your access`}>
        Opening it needs the {needs} section, which the owner grants with the sova users access command (in a terminal).
      </EmptyState>
    );
  }
  if (isPending) return <SkeletonRows rows={6} label="Loading the audit chain" />;
  if (error instanceof ApiError && error.status === 404) {
    return (
      <EmptyState compact title={needs === "positions" ? `This ${noun} is not in a portfolio you can see` : `This ${noun} does not exist, or is not visible on your plan`}>
        {needs === "positions" ? "The link may be from another account, or the row no longer exists." : "The link may be mistyped, or the row is newer than your plan's delay allows."}
      </EmptyState>
    );
  }
  if (error instanceof ApiError && error.status === 400) {
    return (
      <EmptyState compact title="This link does not name a row the audit chain can start from">
        A chain starts from a position, lot, fill, order, decision, signal, call or event.
      </EmptyState>
    );
  }
  if (error) return <ErrorState compact explanation={explainError(error, "The audit chain")} onRetry={() => void refetch()} />;
  const notes = data.notes ?? [];
  return (
    <>
      <ChainSteps chain={data} detail={detail} />
      <OwnerNotes notes={data.owner_notes ?? []} />
      {notes.length > 0 && (
        <ul className="mt-4 mb-0 flex list-none flex-col gap-1 border-t border-line p-0 pt-2 text-data text-muted">
          {notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      )}
    </>
  );
}
