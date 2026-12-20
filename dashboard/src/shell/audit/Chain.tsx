import { useQuery } from "@tanstack/react-query";
import { ApiError } from "../../api/client";
import { explainError } from "../../api/errors";
import { auditChainQuery } from "../../api/queries";
import { EmptyState, ErrorState, SkeletonRows } from "../../ui";
import { NOUN, type ChainRef } from "./chainRef";
import { ChainSteps } from "./ChainSteps";

/** The drawer's body: loads one chain and draws it. Its own chunk, fetched on first open. */
export default function Chain({ target }: { target: ChainRef }) {
  const { data, error, isPending, refetch } = useQuery(auditChainQuery(target.kind, target.id));
  if (isPending) return <SkeletonRows rows={6} label="Loading the audit chain" />;
  if (error instanceof ApiError && error.status === 404) {
    return (
      <EmptyState compact title={`This ${(Object.hasOwn(NOUN, target.kind) ? NOUN[target.kind] : "row")} is not in a portfolio you can see`}>
        The link may be from another account, or the row no longer exists.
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
      <ChainSteps chain={data} />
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
