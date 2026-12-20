import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { lazy, Suspense, type ReactNode } from "react";
import { memoriesQuery, proposalsQuery } from "../api/queries";
import { explainError } from "../api/errors";
import type { ProposalOut } from "../api/types";
import { useOpenRef } from "../shell/chat/refs";
import { canControl } from "../shell/controls";
import { useMe } from "../shell/MeContext";
import { ProposalItem } from "../shell/proposals/ProposalItem";
import { EmptyState, ErrorState, Icon, SkeletonRows, TabPanel, Tabs, Untrusted } from "../ui";

const route = getRouteApi("/review");
// The owner-memory screens are their own chunk: fetched only for a viewer whose plan has memory.
const ProposedNotes = lazy(() => import("./review/Memories").then((m) => ({ default: m.ProposedNotes })));
const OwnerNotes = lazy(() => import("./review/Memories").then((m) => ({ default: m.OwnerNotes })));
const DecidedNotes = lazy(() => import("./review/Memories").then((m) => ({ default: m.DecidedNotes })));

/** One queue of the inbox. Staged skill versions (M5) are added as a further section. */
function Queue({ title, note, children }: { title: string; note: string; children: ReactNode }) {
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

function Proposals({ items, empty }: { items: readonly ProposalOut[]; empty: ReactNode }) {
  const openRef = useOpenRef();
  if (items.length === 0) return <>{empty}</>;
  return (
    <ul className="m-0 flex max-w-3xl list-none flex-col gap-gap p-0">
      {items.map((proposal) => (
        <li key={proposal.id}>
          <ProposalItem proposal={proposal} onOpenRef={openRef} rejectLabel="Reject" showChat />
        </li>
      ))}
    </ul>
  );
}

/** The memory part of a tab: loading, failure, or the screen. */
function Notes({ children }: { children: ReactNode }) {
  return <Suspense fallback={<SkeletonRows rows={3} label="Loading owner notes" />}>{children}</Suspense>;
}

/**
 * The owner's inbox (plan §6.5): everything an agent drafted and nothing has acted on, and
 * the owner notes Sova's agents read (M4). An item changes something only when it is accepted
 * here, through a confirm dialog. While an admin previews someone, that person's notes are
 * shown read-only and the action proposals, which are the owner's, are not.
 */
export default function Review() {
  const me = useMe();
  const { tab = "waiting" } = route.useSearch();
  const navigate = route.useNavigate();
  const owner = canControl(me);
  const memory = me.memory === true;
  const readOnly = Boolean(me.viewing_as);
  const proposals = useQuery({ ...proposalsQuery, enabled: owner });
  const notes = useQuery({ ...memoriesQuery, enabled: memory });
  if (!owner && !memory) {
    return (
      <EmptyState icon="lock" title={me.viewing_as ? "Review is not available while previewing another person" : "Review is the owner's"}>
        {me.viewing_as ? "Accepting or rejecting a proposal is the owner's own act. Exit the preview to decide." : "It holds actions waiting for the owner's yes or no, which no access grant includes."}
      </EmptyState>
    );
  }
  const pending = (owner && proposals.isPending) || (memory && notes.isPending);
  const items = proposals.data?.items ?? [];
  const waiting = items.filter((proposal) => proposal.status === "proposed");
  const decided = items.filter((proposal) => proposal.status !== "proposed");
  const open = (proposals.data?.open ?? 0) + (notes.data?.open ?? 0);
  const failed = (
    <>
      {proposals.error && <ErrorState explanation={explainError(proposals.error, "The review inbox")} onRetry={() => void proposals.refetch()} />}
      {notes.error && <ErrorState explanation={explainError(notes.error, "Owner notes")} onRetry={() => void notes.refetch()} />}
    </>
  );
  const ready = (!owner || proposals.data) && (!memory || notes.data);
  const tabs = [
    { value: "waiting", label: `Waiting (${open})` },
    ...(memory ? [{ value: "notes", label: "Owner notes" }] : []),
    { value: "history", label: "History" },
  ];
  return (
    <div className="flex flex-col gap-gap p-pad">
      <div>
        <h1 className="m-0 text-title font-semibold">Review</h1>
        <p className="m-0 text-ui text-muted">{readOnly ? "A read-only preview: nothing here can be decided or changed." : "Drafts wait here for your yes or no. Nothing below has changed anything."}</p>
      </div>
      {readOnly && me.viewing_as && (
        <p role="note" className="m-0 flex max-w-3xl items-start gap-1.5 rounded-control border border-line bg-raised px-2 py-1 text-ui">
          <Icon name="eye" className="mt-0.5 shrink-0 text-info" />
          <span className="min-w-0">
            You are previewing the owner notes of <Untrusted>{me.viewing_as.display_name}</Untrusted> as they would see them. Read-only: writes are refused while previewing, and action proposals are the owner's own.
          </span>
        </p>
      )}
      {pending && <SkeletonRows rows={4} label="Loading the review inbox" />}
      {failed}
      {ready && (
        <Tabs
          label="Review"
          value={tabs.some((t) => t.value === tab) ? tab : "waiting"}
          onValueChange={(value) => void navigate({ search: { tab: value === "waiting" ? undefined : (value as "notes" | "history") } })}
          tabs={tabs}
        >
          <TabPanel value="waiting">
            {/* The two queues side by side where there is room for both (plan §6.5). */}
            <div className="grid grid-cols-1 items-start gap-6 min-[1400px]:grid-cols-2">
              {owner && (
                <Queue title="Action proposals" note="Drafted by the assistant in chat: pause, resume, flatten, a new allocation target, a theme merge. Risk limits and allocation bounds can never be proposed.">
                  <Proposals
                    items={waiting}
                    empty={
                      <EmptyState compact icon="check" title="Nothing is waiting for you">
                        When you ask the assistant for an action in chat, it drafts a proposal that appears here and in the conversation. It does nothing until you accept it.
                      </EmptyState>
                    }
                  />
                </Queue>
              )}
              {memory && notes.data && (
                <Notes>
                  <ProposedNotes data={notes.data} readOnly={readOnly} />
                </Notes>
              )}
            </div>
          </TabPanel>
          {memory && notes.data && (
            <TabPanel value="notes">
              <Notes>
                <OwnerNotes data={notes.data} readOnly={readOnly} />
              </Notes>
            </TabPanel>
          )}
          <TabPanel value="history">
            <div className="flex flex-col gap-6">
              {owner && (
                <Queue title="Action proposals" note="Accepted, rejected and expired drafts, newest first. An accepted one names the audit entry of the action it became.">
                  <Proposals
                    items={decided}
                    empty={
                      <EmptyState compact title="No proposal has been decided yet">
                        Accepted and rejected proposals are listed here with your reason; a proposal left for 14 days expires and is listed too.
                      </EmptyState>
                    }
                  />
                </Queue>
              )}
              {memory && notes.data && (
                <Notes>
                  <DecidedNotes data={notes.data} />
                </Notes>
              )}
            </div>
          </TabPanel>
        </Tabs>
      )}
    </div>
  );
}
