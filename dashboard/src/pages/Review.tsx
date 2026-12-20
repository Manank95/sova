import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { lazy, Suspense, type ReactNode } from "react";
import { memoriesQuery, reviewInboxQuery } from "../api/queries";
import { explainError } from "../api/errors";
import type { ProposalOut } from "../api/types";
import { useOpenRef } from "../shell/chat/refs";
import type { ReviewTab } from "../router";
import { canControl } from "../shell/controls";
import { useMe } from "../shell/MeContext";
import { ProposalItem, useProposalDialog } from "../shell/proposals/ProposalItem";
import { useProposals } from "../shell/proposals/useOpenProposals";
import { EmptyState, ErrorState, Icon, SkeletonRows, TabPanel, Tabs, Untrusted } from "../ui";

const route = getRouteApi("/review");
// The owner-memory screens are their own chunk: fetched only for a viewer whose plan has memory.
const ProposedNotes = lazy(() => import("./review/Memories").then((m) => ({ default: m.ProposedNotes })));
const OwnerNotes = lazy(() => import("./review/Memories").then((m) => ({ default: m.OwnerNotes })));
const DecidedNotes = lazy(() => import("./review/Memories").then((m) => ({ default: m.DecidedNotes })));
// The weekly review's queues (M5), each its own chunk: fetched when its tab is first opened.
const SkillVersions = lazy(() => import("./review/SkillVersions"));
const Tuning = lazy(() => import("./review/Tuning").then((m) => ({ default: m.Tuning })));
const DecidedTuning = lazy(() => import("./review/Tuning").then((m) => ({ default: m.DecidedTuning })));
const WeeklyRuns = lazy(() => import("./review/WeeklyRuns"));

/** One queue of the inbox. */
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

/** A queue's cards. The decision dialog is the queue's, checked against `all` (every proposal
 * as the lists hold it now): one decided elsewhere leaves `items`, and its dialog stays open
 * to say so. */
function Proposals({ items, all, empty }: { items: readonly ProposalOut[]; all: readonly ProposalOut[]; empty: ReactNode }) {
  const openRef = useOpenRef();
  const { start, dialog } = useProposalDialog((id) => all.find((proposal) => proposal.id === id) ?? null);
  return (
    <>
      {items.length === 0 ? (
        empty
      ) : (
        <ul className="m-0 flex max-w-3xl list-none flex-col gap-gap p-0">
          {items.map((proposal) => (
            <li key={proposal.id}>
              <ProposalItem proposal={proposal} onOpenRef={openRef} rejectLabel="Reject" showChat onDecide={start} />
            </li>
          ))}
        </ul>
      )}
      {dialog}
    </>
  );
}

/** The memory part of a tab: loading, failure, or the screen. */
function Notes({ children }: { children: ReactNode }) {
  return <Suspense fallback={<SkeletonRows rows={3} label="Loading owner notes" />}>{children}</Suspense>;
}

/** A tab whose screen is its own chunk. */
function Later({ label, children }: { label: string; children: ReactNode }) {
  return <Suspense fallback={<SkeletonRows rows={4} label={label} />}>{children}</Suspense>;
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
  // Every state for History, and the waiting ones asked for on their own.
  const { items: every, list: proposals } = useProposals();
  const notes = useQuery({ ...memoriesQuery, enabled: memory });
  // Per-queue counts (M5); when the inbox cannot be read the lists themselves are counted.
  const inbox = useQuery({ ...reviewInboxQuery, enabled: owner }).data;
  if (!owner && !memory) {
    return (
      <EmptyState icon="lock" title={me.viewing_as ? "Review is not available while previewing another person" : "Review is the owner's"}>
        {me.viewing_as ? "Accepting or rejecting a proposal is the owner's own act. Exit the preview to decide." : "It holds actions waiting for the owner's yes or no, which no access grant includes."}
      </EmptyState>
    );
  }
  const pending = (owner && proposals.isPending) || (memory && notes.isPending);
  const all = every ?? [];
  // Action proposals are chat's; parameter and allocation proposals are the weekly review's
  // and have their own tab.
  const items = all.filter((proposal) => proposal.kind === "action");
  const tuning = all.filter((proposal) => proposal.kind !== "action");
  const waiting = items.filter((proposal) => proposal.status === "proposed");
  const decided = items.filter((proposal) => proposal.status !== "proposed");
  const open = (inbox?.action_proposals ?? waiting.length) + (notes.data?.open ?? 0);
  const tuningOpen = inbox ? inbox.param_proposals + inbox.allocation_proposals : tuning.filter((proposal) => proposal.status === "proposed").length;
  const failed = (
    <>
      {proposals.error && <ErrorState explanation={explainError(proposals.error, "The review inbox")} onRetry={() => void proposals.refetch()} />}
      {notes.error && <ErrorState explanation={explainError(notes.error, "Owner notes")} onRetry={() => void notes.refetch()} />}
    </>
  );
  const ready = (!owner || proposals.data) && (!memory || notes.data);
  const tabs = [
    { value: "waiting", label: `Waiting (${open})` },
    ...(owner
      ? [
          { value: "skills", label: inbox ? `Skill versions (${inbox.skill_versions})` : "Skill versions" },
          { value: "tuning", label: `Parameters & allocation (${tuningOpen})` },
          { value: "runs", label: "Weekly review" },
        ]
      : []),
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
          onValueChange={(value) => void navigate({ search: { tab: value === "waiting" ? undefined : (value as ReviewTab) } })}
          tabs={tabs}
        >
          <TabPanel value="waiting">
            {/* The two queues side by side where there is room for both (plan §6.5). */}
            <div className="grid grid-cols-1 items-start gap-6 min-[1400px]:grid-cols-2">
              {owner && (
                <Queue title="Action proposals" note="Drafted by the assistant in chat: pause, resume, flatten, a new allocation target, a theme merge. Risk limits and allocation bounds can never be proposed.">
                  <Proposals
                    all={all}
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
          {owner && (
            <>
              <TabPanel value="skills">
                <Later label="Loading the skill versions">
                  <SkillVersions />
                </Later>
              </TabPanel>
              <TabPanel value="tuning">
                <Later label="Loading the parameter and allocation proposals">
                  <Tuning items={tuning} />
                </Later>
              </TabPanel>
              <TabPanel value="runs">
                <Later label="Loading the weekly review's runs">
                  <WeeklyRuns />
                </Later>
              </TabPanel>
            </>
          )}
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
                    all={all}
                    items={decided}
                    empty={
                      <EmptyState compact title="No proposal has been decided yet">
                        Accepted and rejected proposals are listed here with your reason; a proposal left for 14 days expires and is listed too.
                      </EmptyState>
                    }
                  />
                </Queue>
              )}
              {owner && tuning.some((proposal) => proposal.status !== "proposed") && (
                <Later label="Loading the decided review proposals">
                  <DecidedTuning items={tuning} />
                </Later>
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
