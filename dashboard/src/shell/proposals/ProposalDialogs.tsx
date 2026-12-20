import { acceptProposal, rejectProposal } from "../../api/mutate";
import type { MutationResult, ProposalOut } from "../../api/types";
import { ConfirmDialog, Untrusted } from "../../ui";
import { ProposalTitle, titleText } from "./Heading";
import { RefList, useOpenRef } from "../chat/refs";
import { QueueMoved, statusSummary, useQueueSnapshot } from "../controlDialogs";
import { useControl } from "../controls";
import { actionWords, changedSince, confirmLabel, drafter, proposedAction } from "./words";

export interface ProposalDecision {
  decision: "accept" | "reject";
  /** The proposal as the screen showed it when the button was pressed. */
  proposal: ProposalOut;
}

interface ProposalDialogProps extends ProposalDecision {
  /** The same proposal as the list holds it now; null once it is gone. */
  live: ProposalOut | null;
  onClose: () => void;
}

function AcceptDialog({ proposal, live, onClose }: Omit<ProposalDialogProps, "decision">) {
  const control = useControl();
  const action = proposedAction(proposal);
  const status = action.kind === "pause" || action.kind === "resume" || action.kind === "flatten" ? action : null;
  const strategy = "strategy" in action ? action.strategy : undefined;
  const { queue, moved } = useQueueSnapshot(status?.strategy ?? "", status !== null);
  const label = confirmLabel(action);
  const openRef = useOpenRef();
  // A target change or a merge can come back with a note of the control's own (every bucket
  // scaled down pro rata, calls left under the dropped theme): it is said, not dropped.
  const done = (result: MutationResult) => {
    if (status) return statusSummary(status.kind, status.strategy, result);
    const said = (result.detail ?? "").replace(/^proposal accepted:\s*/, "").trim().replace(/[.\s]+$/, "");
    return `Accepted: ${titleText(proposal)}${said ? `. The server said: ${said}` : ""}`;
  };
  return (
    <ConfirmDialog
      open
      onOpenChange={(open) => !open && onClose()}
      // The name and the words come from the request that would run, never from the
      // assistant's text; each name it acts on is isolated on its own.
      title={<ProposalTitle proposal={proposal} />}
      description={actionWords(proposal, action, queue)}
      confirmLabel={label.button}
      danger={label.danger}
      ready={action.kind !== "unknown"}
      stale={changedSince(proposal, live)}
      onConfirm={(reason, attemptKey) => control(acceptProposal(proposal.id, reason, strategy), attemptKey, done)}
    >
      <p className="m-0 text-ui">
        This was drafted by {drafter(proposal)}. Accepting runs the action as you, with the reason you give below; the server refuses it if the state it was drafted against has changed.
      </p>
      {(proposal.targets ?? []).length > 0 && <RefList refs={proposal.targets ?? []} onOpen={openRef} label="Acts on" />}
      {proposal.reason && (
        <div className="rounded-control border border-line p-2">
          <p className="m-0 text-data text-muted">{drafter(proposal) === "the assistant" ? "The assistant's reason" : "The weekly reviewer's reason"} (model-written, shown as text)</p>
          <p className="m-0 text-ui [overflow-wrap:anywhere]">
            <Untrusted>{proposal.reason}</Untrusted>
          </p>
        </div>
      )}
      {moved && status && status.kind !== "resume" && <QueueMoved now={moved} />}
    </ConfirmDialog>
  );
}

function RejectDialog({ proposal, live, onClose }: Omit<ProposalDialogProps, "decision">) {
  const control = useControl();
  return (
    <ConfirmDialog
      open
      onOpenChange={(open) => !open && onClose()}
      title="Reject this proposal"
      description={`"${titleText(proposal)}" is marked rejected with your reason and leaves the open list. Nothing else changes, and a rejected proposal cannot be reopened: ask for a new one.`}
      confirmLabel="Reject proposal"
      stale={changedSince(proposal, live)}
      onConfirm={(reason, attemptKey) => control(rejectProposal(proposal.id, reason), attemptKey, () => "Proposal rejected; nothing was changed")}
    />
  );
}

/** Accept or reject one proposal. Its own chunk: fetched when a decision is first opened. */
export default function ProposalDialog({ decision, ...rest }: ProposalDialogProps) {
  return decision === "accept" ? <AcceptDialog {...rest} /> : <RejectDialog {...rest} />;
}
