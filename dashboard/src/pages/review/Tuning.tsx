import { Link } from "@tanstack/react-router";
import { useState, type ReactNode } from "react";
import { acceptParamProposal, rejectProposal } from "../../api/mutate";
import type { BacktestFigures, EvalWindow, ProposalOut, ReviewProposalDetail } from "../../api/types";
import { formatStamp } from "../../lib/format";
import { useOpenRef } from "../../shell/chat/refs";
import { useControl } from "../../shell/controls";
import { ProposalItem } from "../../shell/proposals/ProposalItem";
import { blocked, changedSince } from "../../shell/proposals/words";
import { Badge, Button, ConfirmDialog, EmptyState, Icon, Untrusted } from "../../ui";
import { Facts, ModelText, Note, plain, ReviewerWords, signed, WRAP } from "./parts";

const STATE: Record<ProposalOut["status"], string> = { proposed: "Waiting for you", accepted: "Accepted", rejected: "Rejected", expired: "Expired" };
const number = (value: unknown): number | null => (typeof value === "number" && Number.isFinite(value) ? value : null);
const show = (value: number | null | undefined) => (value === null || value === undefined ? "not set" : String(value));

/** The value in force the proposal was drafted against: what the accept dialog sends back. */
export const draftedOn = (proposal: ProposalOut): number | null => number(proposal.expected.value);

const LABEL: Record<EvalWindow["label"], string> = { full: "Whole window", earlier: "Earlier half", later: "Later half" };
/** What the server's per-window comparison says, in words. */
const COMPARISON: Record<string, string> = {
  better: "proposed better, beyond the noise margin",
  worse: "proposed worse, beyond the noise margin",
  noise: "within noise",
  stops: "the proposed value makes no trade",
  idle: "the value in force makes no trade",
  idle_both: "no trades either way",
  degraded: "not a complete run: no comparison",
  error: "did not run",
};

function Cell({ figures, field, digits, sign = false }: { figures: BacktestFigures | null | undefined; field: "total_return_pct" | "sharpe" | "max_drawdown_pct"; digits: number; sign?: boolean }) {
  if (!figures || figures.error) return <span className="text-muted">not run</span>;
  const value = figures[field];
  return <>{sign ? signed(value, digits) : plain(value, digits)}</>;
}

/** The backtest of the value in force against the proposed one, per window. */
export function BacktestTable({ review }: { review: ReviewProposalDetail }) {
  const evaluation = review.evaluation;
  if (!evaluation || !evaluation.evaluated) {
    return (
      <p className="m-0 text-ui">
        <span className="font-semibold">Not measured: </span>
        {evaluation?.reason || "no backtest was run for this change."}
      </p>
    );
  }
  const windows = evaluation.windows ?? [];
  const th = "border-b border-line px-2 py-1 text-left text-data font-normal whitespace-nowrap text-muted";
  const td = "border-b border-line px-2 py-1 text-right whitespace-nowrap";
  return (
    <div className="flex flex-col gap-1">
      <div className="sv-scroll overflow-x-auto">
        <table aria-label={`Backtest of ${review.strategy} ${review.key ?? ""}`} className="border-collapse font-data text-data">
          <thead>
            <tr>
              <th scope="col" className={th}>Window</th>
              <th scope="col" className={th}>Value</th>
              <th scope="col" className={`${th} text-right`}>Return %</th>
              <th scope="col" className={`${th} text-right`}>Sharpe</th>
              <th scope="col" className={`${th} text-right`}>Max drawdown %</th>
              <th scope="col" className={`${th} text-right`}>Trades</th>
            </tr>
          </thead>
          <tbody>
            {windows.flatMap((window) =>
              (["current", "proposed"] as const).map((side) => {
                const figures = window[side];
                return (
                  <tr key={`${window.label}-${side}`}>
                    {side === "current" && (
                      <th scope="row" rowSpan={2} className="border-b border-line px-2 py-1 text-left align-top font-normal">
                        {LABEL[window.label]}
                        <span className="block text-muted">
                          {window.start} to {window.end}
                        </span>
                        {window.comparison && (
                          <span className="block text-muted">
                            {COMPARISON[window.comparison] ?? window.comparison}
                            {typeof window.sharpe_margin === "number" && ` (noise ±${window.sharpe_margin.toFixed(2)} Sharpe)`}
                          </span>
                        )}
                      </th>
                    )}
                    <td className="border-b border-line px-2 py-1">
                      {side === "current" ? `in force, ${show(review.current)}` : `proposed, ${show(review.proposed)}`}
                      {figures?.error && <span className={`block text-muted ${WRAP}`}>{figures.error}</span>}
                    </td>
                    <td className={td}><Cell figures={figures} field="total_return_pct" digits={2} sign /></td>
                    <td className={td}><Cell figures={figures} field="sharpe" digits={2} /></td>
                    <td className={td}><Cell figures={figures} field="max_drawdown_pct" digits={2} /></td>
                    <td className={td}>{figures && !figures.error ? show(figures.trades) : <span className="text-muted">not run</span>}</td>
                  </tr>
                );
              }),
            )}
          </tbody>
        </table>
      </div>
      <p className="m-0 text-ui">
        <span className="font-semibold">Verdict: </span>
        {evaluation.verdict}
        {!evaluation.evidence && <Badge>Not evidence</Badge>}
      </p>
      {evaluation.method && <Note>{evaluation.method}. It informs you; it is not a promotion gate.</Note>}
    </div>
  );
}

/** Accept: sends the value in force the dialog OPENED on, so a stale screen is refused (409). */
function AcceptParam({ proposal, live, onClose }: { proposal: ProposalOut; live: ProposalOut | null; onClose: () => void }) {
  const control = useControl();
  const review = proposal.review!;
  // Captured once, when the dialog opens (lessons/0028); never re-read at submit time.
  const [shown] = useState<number | null>(() => draftedOn(proposal));
  return (
    <ConfirmDialog
      open
      onOpenChange={(open) => !open && onClose()}
      title={`Set ${review.strategy} ${review.key ?? ""} to ${show(review.proposed)}`}
      description={`${review.strategy} runs with ${review.key} = ${show(review.proposed)} instead of ${show(shown)} from its next run. The change is recorded as a configuration change and listed on the strategy's Config tab.`}
      confirmLabel="Apply parameter"
      ready={shown !== null}
      stale={changedSince(proposal, live)}
      onConfirm={(reason, attemptKey) => control(acceptParamProposal(proposal.id, reason, shown, review.strategy), attemptKey, `Accepted: ${proposal.summary}`)}
    >
      <p className="m-0 text-ui">
        Drafted by the weekly reviewer against {review.key} = {show(shown)}. The server checks the allowed range ({review.bounds ? `${review.bounds.lo} to ${review.bounds.hi}` : "the review's list"}) again and refuses if the value in force is no longer {show(shown)}. There is no undo button: a later proposal, or a hand edit, sets it back.
      </p>
      {review.evaluation && !review.evaluation.evaluated && <p className="m-0 text-ui font-semibold">Nothing was measured before this change: {review.evaluation.reason}</p>}
    </ConfirmDialog>
  );
}

function RejectParam({ proposal, live, onClose }: { proposal: ProposalOut; live: ProposalOut | null; onClose: () => void }) {
  const control = useControl();
  return (
    <ConfirmDialog
      open
      onOpenChange={(open) => !open && onClose()}
      title="Reject this proposal"
      description={`"${proposal.summary}" is marked rejected with your reason. Nothing changes, and the weekly review does not propose the same value again for 28 days.`}
      confirmLabel="Reject proposal"
      stale={changedSince(proposal, live)}
      onConfirm={(reason, attemptKey) => control(rejectProposal(proposal.id, reason), attemptKey, "Proposal rejected; nothing was changed")}
    />
  );
}

/** One parameter proposal of the weekly review: the change, its range, its backtest, its evidence. */
export function ParamProposal({ proposal }: { proposal: ProposalOut }) {
  const [deciding, setDeciding] = useState<{ decision: "accept" | "reject"; proposal: ProposalOut } | null>(null);
  const review = proposal.review;
  const open = proposal.status === "proposed";
  const why = blocked(proposal);
  if (!review) return null;
  return (
    <article data-proposal={proposal.id} className="flex min-w-0 flex-col gap-2 rounded-panel border border-line bg-surface p-pad">
      <header className="flex flex-wrap items-start gap-x-2 gap-y-1">
        <Icon name="review" className="mt-0.5 shrink-0 text-muted" />
        <h3 className={`m-0 min-w-0 flex-1 basis-40 text-ui font-semibold ${WRAP}`}>{proposal.summary}</h3>
        {why ? <Badge tone="signal">{why.badge}</Badge> : <Badge>{STATE[proposal.status]}</Badge>}
      </header>
      <dl className="m-0 flex flex-wrap gap-x-6 gap-y-1 text-ui">
        <div>
          <dt className="text-data text-muted">Strategy</dt>
          <dd className="m-0">
            <Link to="/strategies/$key" params={{ key: review.strategy }} search={{ tab: "config" }} className="underline underline-offset-2 hover:text-text">
              {review.strategy}
            </Link>
          </dd>
        </div>
        <div>
          <dt className="text-data text-muted">Parameter</dt>
          <dd className="m-0 font-data">{review.key}</dd>
        </div>
        <div>
          <dt className="text-data text-muted">Change</dt>
          <dd className="m-0 font-data">
            {show(review.current)} → {show(review.proposed)}
          </dd>
        </div>
        {review.bounds && (
          <div>
            <dt className="text-data text-muted">Allowed range</dt>
            <dd className="m-0 font-data">
              {review.bounds.lo} to {review.bounds.hi} ({review.bounds.kind === "int" ? "whole numbers" : "decimal"}){review.bounds.source ? `, from ${review.bounds.source}` : ""}
            </dd>
          </div>
        )}
      </dl>
      <BacktestTable review={review} />
      <ReviewerWords model={review.model} />
      {review.judge && <p className="m-0 text-ui">{review.judge}.</p>}
      <Facts facts={review.facts} />
      <p className="m-0 font-data text-data text-muted">
        Drafted {formatStamp(proposal.created_at)} by the weekly review
        {proposal.decided_at && `. ${STATE[proposal.status]} ${formatStamp(proposal.decided_at)}`}
        {typeof proposal.audit_id === "number" && `. Audit entry ${proposal.audit_id} is the change it became`}.
      </p>
      {proposal.decision_reason && (
        <p className={`m-0 text-data ${WRAP}`}>
          <span className="text-muted">Your reason: </span>
          <Untrusted>{proposal.decision_reason}</Untrusted>
        </p>
      )}
      {why && (
        <p role="note" className="m-0 flex items-start gap-1.5 text-ui">
          <Icon name="warn" className="mt-0.5 shrink-0 text-signal" />
          <span className={`min-w-0 ${WRAP}`}>{why.words}</span>
        </p>
      )}
      {open && (
        <div className="flex flex-wrap gap-2">
          <Button variant="primary" disabled={why !== null || draftedOn(proposal) === null} onClick={() => setDeciding({ decision: "accept", proposal })}>
            Review and accept
          </Button>
          <Button onClick={() => setDeciding({ decision: "reject", proposal })}>Reject</Button>
        </div>
      )}
      {deciding?.decision === "accept" && <AcceptParam proposal={deciding.proposal} live={proposal} onClose={() => setDeciding(null)} />}
      {deciding?.decision === "reject" && <RejectParam proposal={deciding.proposal} live={proposal} onClose={() => setDeciding(null)} />}
    </article>
  );
}

const FIGURE_WORDS: [string, string, (value: unknown) => string][] = [
  ["base_pct", "Owner target", (v) => `${v}%`],
  ["effective_after_pct", "Effective after accepting, estimated", (v) => (number(v) === null ? "not known" : `${v}%`)],
  ["tilt_pts", "Allocator tilt", (v) => `${signed(number(v), 2)} points`],
  ["closed_trades", "Closed trades", String],
  ["hit_rate", "Closed trades that won", (v) => (number(v) === null ? "none" : `${Math.round(number(v)! * 100)}%`)],
  ["sharpe", "Realized Sharpe", (v) => plain(number(v), 2)],
  ["sharpe_days", "Days of realized P&L", String],
  ["drawdown_pct", "Drawdown, % of bucket", (v) => plain(number(v), 1)],
  ["scored_predictions", "Scored calls", String],
  ["brier", "Brier", (v) => plain(number(v), 3)],
];

/** The allocator's figures behind an allocation proposal: the number is the formula's. */
function AllocationEvidence({ review }: { review: ReviewProposalDetail }) {
  const figures = review.figures ?? {};
  return (
    <section aria-label="The allocator's figures" className="flex flex-col gap-1 rounded-control border border-line p-2">
      <p className="m-0 text-ui">
        The allocator&apos;s own formula says <span className="font-semibold">{review.direction ?? "no change"}</span>: the target above is its number, clamped to the stored bounds {String(figures.min_pct ?? "?")}% to {String(figures.max_pct ?? "?")}%. The reviewer only endorsed it.
        {number(figures.effective_after_pct) !== null && ` The allocator keeps tilting on top of the new target, so the share in force afterwards is about ${figures.effective_after_pct}%.`}
      </p>
      <dl className="m-0 grid grid-cols-2 gap-x-6 gap-y-0.5 font-data text-data sm:grid-cols-3">
        {FIGURE_WORDS.filter(([key]) => key in figures).map(([key, label, words]) => (
          <div key={key} className="flex justify-between gap-2">
            <dt className="text-muted">{label}</dt>
            <dd className="m-0">{words(figures[key])}</dd>
          </div>
        ))}
      </dl>
      {review.judge && <Note>Judged by {review.judge}.</Note>}
      <ModelText label="The reviewer's words (model-written)" text={review.model?.rationale} />
    </section>
  );
}

function List({ items, empty, render }: { items: readonly ProposalOut[]; empty: ReactNode; render: (proposal: ProposalOut) => ReactNode }) {
  if (items.length === 0) return <>{empty}</>;
  return (
    <ul className="m-0 flex max-w-3xl list-none flex-col gap-gap p-0">
      {items.map((proposal) => (
        <li key={proposal.id}>{render(proposal)}</li>
      ))}
    </ul>
  );
}

function Allocation({ proposal }: { proposal: ProposalOut }) {
  const openRef = useOpenRef();
  return <ProposalItem proposal={proposal} onOpenRef={openRef} rejectLabel="Reject" showChat extra={proposal.review ? <AllocationEvidence review={proposal.review} /> : null} />;
}

function Section({ title, note, children }: { title: string; note: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="flex min-w-0 flex-col gap-2">
      <div>
        <h2 className="m-0 text-body font-semibold">{title}</h2>
        <Note>{note}</Note>
      </div>
      {children}
    </section>
  );
}

/** Review › Parameters & allocation (M5): what the weekly review proposes for the code strategies. */
export function Tuning({ items }: { items: readonly ProposalOut[] }) {
  const params = items.filter((proposal) => proposal.kind === "param" && proposal.status === "proposed");
  const allocations = items.filter((proposal) => proposal.kind === "allocation" && proposal.status === "proposed");
  return (
    <div className="grid grid-cols-1 items-start gap-6 min-[1400px]:grid-cols-2">
      <Section title="Parameter proposals" note="One key of one strategy, inside a range taken from the strategy's own spec. Never sizing, capital, allocation, limits, status, universe or broker. Each is backtested against the value in force before it is shown, where a backtest can measure it.">
        <List items={params} render={(proposal) => <ParamProposal proposal={proposal} />} empty={<EmptyState compact icon="check" title="No parameter proposal is waiting">The weekly review proposes a parameter only where a figure shows a problem the range allows it to address.</EmptyState>} />
      </Section>
      <Section title="Allocation proposals" note="A new owner target inside the stored bounds, only where every realized input of the allocator is measured and its formula is at its cap (it asks for more than the monthly tilt may give). The number is the formula's, and the allocator keeps tilting on top of it; accepting runs the allocation control.">
        <List items={allocations} render={(proposal) => <Allocation proposal={proposal} />} empty={<EmptyState compact icon="check" title="No allocation proposal is waiting">Most strategies do not have enough closed trades and days of realized P&L yet for the evidence bar.</EmptyState>} />
      </Section>
    </div>
  );
}

/** The weekly review's decided proposals, for History. */
export function DecidedTuning({ items }: { items: readonly ProposalOut[] }) {
  const decided = items.filter((proposal) => proposal.status !== "proposed");
  return (
    <Section title="Parameter and allocation proposals" note="The weekly review's proposals you accepted or rejected, and those that expired after 14 days.">
      <List items={decided} empty={null} render={(proposal) => (proposal.kind === "param" ? <ParamProposal proposal={proposal} /> : <Allocation proposal={proposal} />)} />
    </Section>
  );
}
