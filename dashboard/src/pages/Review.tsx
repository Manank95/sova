import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import type { ReactNode } from "react";
import { proposalsQuery } from "../api/queries";
import { explainError } from "../api/errors";
import type { ProposalOut } from "../api/types";
import { useOpenRef } from "../shell/chat/refs";
import { canControl } from "../shell/controls";
import { useMe } from "../shell/MeContext";
import { ProposalItem } from "../shell/proposals/ProposalItem";
import { EmptyState, ErrorState, SkeletonRows, TabPanel, Tabs } from "../ui";

const route = getRouteApi("/review");

/** One queue of the inbox. Memory proposals (M4) and staged skill versions (M5) are added as
 * further sections beside this one. */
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

/**
 * The owner's inbox (plan §6.5): everything an agent drafted and nothing has acted on. An
 * item changes something only when it is accepted here, through the same confirm dialog as
 * the control it runs.
 */
export default function Review() {
  const me = useMe();
  const { tab = "waiting" } = route.useSearch();
  const navigate = route.useNavigate();
  const owner = canControl(me);
  const { data, error, isPending, refetch } = useQuery({ ...proposalsQuery, enabled: owner });
  if (!owner) {
    return (
      <EmptyState icon="lock" title={me.viewing_as ? "Review is not available while previewing another person" : "Review is the owner's"}>
        {me.viewing_as ? "Accepting or rejecting a proposal is the owner's own act. Exit the preview to decide." : "It holds actions waiting for the owner's yes or no, which no access grant includes."}
      </EmptyState>
    );
  }
  const items = data?.items ?? [];
  const waiting = items.filter((proposal) => proposal.status === "proposed");
  const decided = items.filter((proposal) => proposal.status !== "proposed");
  return (
    <div className="flex flex-col gap-gap p-pad">
      <div>
        <h1 className="m-0 text-title font-semibold">Review</h1>
        <p className="m-0 text-ui text-muted">Drafts wait here for your yes or no. Nothing below has changed anything.</p>
      </div>
      {isPending && <SkeletonRows rows={4} label="Loading the review inbox" />}
      {error && <ErrorState explanation={explainError(error, "The review inbox")} onRetry={() => void refetch()} />}
      {data && (
        <Tabs
          label="Review"
          value={tab}
          onValueChange={(value) => void navigate({ search: { tab: value === "history" ? "history" : undefined } })}
          tabs={[
            { value: "waiting", label: `Waiting (${data.open})` },
            { value: "history", label: "History" },
          ]}
        >
          <TabPanel value="waiting">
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
          </TabPanel>
          <TabPanel value="history">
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
          </TabPanel>
        </Tabs>
      )}
    </div>
  );
}
