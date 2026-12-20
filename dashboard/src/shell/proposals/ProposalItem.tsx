import { Link } from "@tanstack/react-router";
import { lazy, Suspense, useState, type ReactNode } from "react";
import type { ChatRef, ProposalOut } from "../../api/types";
import { formatStamp } from "../../lib/format";
import { Badge, Button, Icon, Untrusted } from "../../ui";
import { RefList } from "../chat/refs";
import { ProposalTitle } from "./Heading";
import type { ProposalDecision } from "./ProposalDialogs";
import { actionWords, blocked, drafter, proposedAction } from "./words";

const ProposalDialog = lazy(() => import("./ProposalDialogs"));

export type StartProposalDecision = (decision: ProposalDecision["decision"], proposal: ProposalOut) => void;

/**
 * Opens one decision dialog on a snapshot of the proposal, and renders it while open.
 * `liveOf` finds the same proposal as the lists hold it now. Held by the list rather than the
 * card: a proposal decided elsewhere leaves the waiting list, and the open dialog must stay
 * to say so, with the reason already typed.
 */
export function useProposalDialog(liveOf: (id: string) => ProposalOut | null) {
  const [open, setOpen] = useState<ProposalDecision | null>(null);
  const dialog = open && (
    <Suspense fallback={null}>
      <ProposalDialog {...open} live={liveOf(open.proposal.id)} onClose={() => setOpen(null)} />
    </Suspense>
  );
  const start: StartProposalDecision = (decision, proposal) => setOpen({ decision, proposal });
  return { start, dialog };
}

const STATE: Record<ProposalOut["status"], string> = { proposed: "Waiting for you", accepted: "Accepted", rejected: "Rejected", expired: "Expired" };

interface ProposalItemProps {
  proposal: ProposalOut;
  onOpenRef: (ref: ChatRef) => void;
  /** The word on the button that rejects: "Dismiss" in chat, "Reject" in the inbox. */
  rejectLabel: string;
  /** Link to the conversation that drafted it (the inbox; a chat card is already in it). */
  showChat?: boolean;
  /** More about it, after the reason: the weekly review's figures for an allocation (M5). */
  extra?: ReactNode;
  /** Opens a decision dialog (the list's); without it the card holds its own. */
  onDecide?: StartProposalDecision;
}

/**
 * One drafted action: what it would do, why the assistant drafted it, what it rests on, and
 * the two decisions. Neither button acts: each opens a confirm dialog that asks for the
 * owner's own reason. The dialog works from the proposal as it was when the button was
 * pressed (lessons/0028); a change since then is said and blocks the submit.
 */
export function ProposalItem({ proposal, onOpenRef, rejectLabel, showChat = false, extra, onDecide }: ProposalItemProps) {
  const own = useProposalDialog(() => proposal);
  const start = onDecide ?? own.start;
  const action = proposedAction(proposal);
  const open = proposal.status === "proposed";
  const why = blocked(proposal);
  return (
    <article data-proposal={proposal.id} className="flex min-w-0 flex-col gap-2 rounded-panel border border-line bg-surface p-pad">
      <header className="flex flex-wrap items-start gap-x-2 gap-y-1">
        <Icon name="review" className="mt-0.5 shrink-0 text-muted" />
        <h3 className="m-0 min-w-0 flex-1 basis-40 text-ui font-semibold [overflow-wrap:anywhere]">
          <ProposalTitle proposal={proposal} />
        </h3>
        {why ? <Badge tone="signal">{why.badge}</Badge> : <Badge>{STATE[proposal.status]}</Badge>}
      </header>
      {open && <p className="m-0 text-ui">{actionWords(proposal, action)}</p>}
      {(proposal.targets ?? []).length > 0 && (
        <div>
          <p className="m-0 mb-0.5 text-data text-muted">Acts on</p>
          <RefList refs={proposal.targets ?? []} onOpen={onOpenRef} label="Acts on" />
        </div>
      )}
      {proposal.reason && (
        <div>
          <p className="m-0 text-data text-muted">{drafter(proposal) === "the assistant" ? "The assistant's reason" : "The weekly reviewer's reason"} (model-written)</p>
          <p className="m-0 text-ui [overflow-wrap:anywhere]">
            <Untrusted>{proposal.reason}</Untrusted>
          </p>
        </div>
      )}
      {extra}
      {(proposal.evidence ?? []).length > 0 && (
        <div>
          <p className="m-0 mb-0.5 text-data text-muted">Rests on</p>
          <RefList refs={proposal.evidence ?? []} onOpen={onOpenRef} label="Evidence" />
        </div>
      )}
      <p className="m-0 font-data text-data text-muted">
        Drafted {formatStamp(proposal.created_at)}
        {showChat && proposal.chat_session_id && (
          <>
            {" in "}
            <Link to="/chat" search={{ session: proposal.chat_session_id }} className="underline underline-offset-2 hover:text-text">
              a chat
            </Link>
          </>
        )}
        {showChat && !proposal.chat_session_id && `, by ${proposal.created_by_kind === "agent_run" ? "the weekly review" : proposal.created_by_kind.replace(/_/g, " ")}`}
        {proposal.decided_at && `. ${STATE[proposal.status]} ${formatStamp(proposal.decided_at)}`}
        {typeof proposal.audit_id === "number" && `. Audit entry ${proposal.audit_id} is the action it became`}.
      </p>
      {proposal.decision_reason && (
        <p className="m-0 text-data [overflow-wrap:anywhere]">
          <span className="text-muted">Your reason: </span>
          <Untrusted>{proposal.decision_reason}</Untrusted>
        </p>
      )}
      {why && (
        <p role="note" className="m-0 flex items-start gap-1.5 text-ui">
          <Icon name="warn" className="mt-0.5 shrink-0 text-signal" />
          <span className="min-w-0 [overflow-wrap:anywhere]">{why.words}</span>
        </p>
      )}
      {(open || proposal.status === "expired") && (
        <div className="flex flex-wrap gap-2">
          {open && (
            <Button variant="primary" disabled={why !== null || action.kind === "unknown"} onClick={() => start("accept", proposal)}>
              Review and confirm
            </Button>
          )}
          <Button onClick={() => start("reject", proposal)}>{rejectLabel}</Button>
        </div>
      )}
      {!onDecide && own.dialog}
    </article>
  );
}
