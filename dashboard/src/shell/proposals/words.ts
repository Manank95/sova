import type { ProposalOut } from "../../api/types";
import { mergeWords } from "../../pages/themes/MergeDialog";
import { STATUS_LABEL, statusBody, targetWords, type Queue, type StatusKind } from "../controlDialogs";

/** What accepting a proposal sends, read from the stored request (`ProposalOut.request`). */
type ProposedAction =
  | { kind: StatusKind; strategy: string }
  | { kind: "set_target"; strategy: string; target: number }
  | { kind: "theme_merge" }
  | { kind: "unknown" };

const segment = (value: string) => {
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
};

export function proposedAction(proposal: ProposalOut): ProposedAction {
  const path = typeof proposal.request.path === "string" ? proposal.request.path : "";
  const body = proposal.request.body && typeof proposal.request.body === "object" ? (proposal.request.body as Record<string, unknown>) : {};
  const status = /\/strategies\/([^/]+)\/(pause|resume|flatten)$/.exec(path);
  if (status && status[2] === proposal.action) return { kind: status[2] as StatusKind, strategy: segment(status[1]!) };
  const target = /\/portfolio\/allocations\/([^/]+)$/.exec(path);
  if (proposal.action === "set_target" && target && typeof body.target_pct === "number") return { kind: "set_target", strategy: segment(target[1]!), target: body.target_pct };
  if (proposal.action === "theme_merge") return { kind: "theme_merge" };
  return { kind: "unknown" };
}

const number = (value: unknown): number | null => (typeof value === "number" && Number.isFinite(value) ? value : null);

/**
 * What will happen if the proposal is accepted, in the words of the confirm dialog of the
 * control it runs (pause, resume, flatten, set target, theme merge). `queue` holds the queued
 * orders when the screen knows them.
 */
export function actionWords(proposal: ProposalOut, action: ProposedAction, queue: Queue = { buys: null, sells: null }): string {
  if (action.kind === "unknown") return "This screen does not know this kind of action, so it cannot be accepted from here.";
  if (action.kind === "theme_merge") return mergeWords(null);
  if (action.kind === "set_target") {
    const current = number(proposal.expected.target_pct);
    const lo = number(proposal.expected.min_pct) ?? 0;
    const hi = number(proposal.expected.max_pct) ?? 100;
    const now = current === null ? "The new target must stay inside the stored bounds and is in force at once: the next run sizes against it." : targetWords(current, lo, hi);
    return `Sets the owner target of ${action.strategy} to ${action.target}% of equity. ${now}`;
  }
  return statusBody(action.kind, action.strategy, queue);
}

/** The verb on the confirm button: the one the control's own dialog uses. */
export function confirmLabel(action: ProposedAction): { button: string; danger: boolean } {
  if (action.kind === "set_target") return { button: "Set target", danger: false };
  if (action.kind === "theme_merge") return { button: "Merge themes", danger: true };
  if (action.kind === "unknown") return { button: "Accept", danger: false };
  return { button: STATUS_LABEL[action.kind].button, danger: STATUS_LABEL[action.kind].danger };
}

/** The stored draft and the action it would run disagree (`stale_detail`, proposals.py). */
export const inconsistent = (proposal: ProposalOut): boolean => proposal.stale_detail.startsWith("inconsistent proposal");

/** Why an open proposal cannot be accepted now, and its badge; null when it can. */
export function blocked(proposal: ProposalOut): { badge: string; words: string } | null {
  if (proposal.status === "expired") return { badge: "Expired", words: "Expired: it is more than 14 days old. Ask for a fresh one." };
  if (proposal.status !== "proposed") return null;
  if (inconsistent(proposal)) return { badge: "Inconsistent", words: "This proposal no longer matches what it would do; dismiss it and ask again." };
  if (proposal.stale) return { badge: "Stale", words: `Stale: accepting it is refused because ${(proposal.stale_detail || "the state it was drafted against has changed").replace(/[.\s]+$/, "")}. Reject it and ask again.` };
  return null;
}

/** What the dialog must say when the proposal changed while it was open; null when it did not. */
export function changedSince(opened: ProposalOut, live: ProposalOut | null): string | null {
  if (!live) return "This proposal is no longer listed.";
  if (live.status !== opened.status) return `This proposal is now ${live.status}.`;
  if (inconsistent(live) && !inconsistent(opened)) return "This proposal no longer matches what it would do; dismiss it and ask again.";
  if (live.stale && !opened.stale) return `The state it was drafted against has moved${live.stale_detail ? `: ${live.stale_detail}` : ""}.`;
  return null;
}

/** Who drafted it, in our words: the weekly review's proposals (M5) name their run. */
export const drafter = (proposal: ProposalOut): string => (proposal.created_by_kind === "agent_run" ? "the weekly reviewer" : "the assistant");
