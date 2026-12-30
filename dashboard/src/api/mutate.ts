import type { QueryClient, QueryKey } from "@tanstack/react-query";
import { apiUrl, failureDetail, requestHeaders, v1 } from "./client";
import { keys } from "./queries";
import type { BoundsBody, ManualCancelBody, ManualOpenBody, ManualOrderBody, MemoryAccept, MemoryCreate, MemoryEdit, MemoryReason, MutationResult, ProposalAccept, ReasonBody, ResearchRunBody, RiskLimitBody, SkillActivateBody, TargetBody, ThemeMergeBody } from "./types";

/** One owner action: where it goes, what it says, and which strategy it touches. */
export interface MutationRequest {
  method: "POST" | "PUT" | "PATCH" | "DELETE";
  path: string;
  body: ReasonBody | TargetBody | BoundsBody | RiskLimitBody | ThemeMergeBody | ResearchRunBody | MemoryCreate | MemoryEdit | MemoryAccept | MemoryReason | ProposalAccept | SkillActivateBody | ManualOpenBody | ManualOrderBody | ManualCancelBody;
  /** The strategy whose screens must refetch afterwards. */
  strategy?: string;
  /** Further query groups this action changes, beyond the fund's own. */
  touches?: QueryKey[];
}

const enc = encodeURIComponent;

export const pauseStrategy = (key: string, reason: string): MutationRequest => ({
  method: "POST",
  path: v1(`/strategies/${enc(key)}/pause`),
  body: { reason },
  strategy: key,
});

export const resumeStrategy = (key: string, reason: string): MutationRequest => ({
  method: "POST",
  path: v1(`/strategies/${enc(key)}/resume`),
  body: { reason },
  strategy: key,
});

export const flattenStrategy = (key: string, reason: string): MutationRequest => ({
  method: "POST",
  path: v1(`/strategies/${enc(key)}/flatten`),
  body: { reason },
  strategy: key,
});

export const setTarget = (key: string, body: TargetBody): MutationRequest => ({
  method: "PUT",
  path: v1(`/portfolio/allocations/${enc(key)}`),
  body,
  strategy: key,
});

export const setBounds = (key: string, body: BoundsBody): MutationRequest => ({
  method: "PUT",
  path: v1(`/portfolio/allocations/${enc(key)}/bounds`),
  body,
  strategy: key,
});

export const setRiskLimit = (key: string, body: RiskLimitBody): MutationRequest => ({
  method: "PUT",
  path: v1(`/risk-limits/${enc(key)}`),
  body,
});

/** Files the dropped theme's events under the kept one and retires it (admin). */
export const mergeThemes = (body: ThemeMergeBody): MutationRequest => ({
  method: "POST",
  path: v1("/themes/merge"),
  body,
  touches: [keys.themes],
});

/**
 * Accepts a proposal an agent drafted: the server runs the action it names (pause, resume,
 * flatten, set target, theme merge) as the owner, with the owner's own reason. Refused (409)
 * when it was already decided, has expired, or the state it was drafted against has moved.
 */
export const acceptProposal = (id: string, reason: string, strategy?: string): MutationRequest => ({
  method: "POST",
  path: v1(`/proposals/${enc(id)}/accept`),
  body: { reason },
  strategy,
  touches: [keys.themes],
});

/**
 * Accepts a parameter proposal of the weekly review (M5). `shown` is the value in force the
 * dialog showed when it opened: the server refuses (409) when that is no longer the value in
 * force, so a stale screen cannot apply a change drafted against another one.
 */
export const acceptParamProposal = (id: string, reason: string, shown: number | null, strategy?: string): MutationRequest => ({
  method: "POST",
  path: v1(`/proposals/${enc(id)}/accept`),
  body: { reason, expected: { value: shown } },
  strategy,
  touches: [keys.calls],
});

/**
 * Puts a skill version into force (M5): a staged draft, or a retired one (the rollback).
 * `expected_active_id` is the version in force the dialog showed when it opened; a draft that
 * was never measured needs `unevaluated_ack`.
 */
export const activateSkillVersion = (id: string, body: SkillActivateBody): MutationRequest => ({
  method: "POST",
  path: v1(`/skill-versions/${enc(id)}/activate`),
  body,
  touches: [keys.calls],
});

export const rejectSkillVersion = (id: string, reason: string): MutationRequest => ({
  method: "POST",
  path: v1(`/skill-versions/${enc(id)}/reject`),
  body: { reason },
});

export const rejectProposal = (id: string, reason: string): MutationRequest => ({
  method: "POST",
  path: v1(`/proposals/${enc(id)}/reject`),
  body: { reason },
});

/** Queues one research swarm on a stored event for the worker. `detail` of the result is the run id. */
export const queueResearch = (eventId: string, reason: string): MutationRequest => ({
  method: "POST",
  path: v1("/research/runs"),
  body: { kind: "swarm", event_id: eventId, reason },
  touches: [["ops"], keys.news],
});

// ---- owner memory (M4). Every write is the viewer's own note; `detail` of the result is the
// id of the note in force afterwards (a new id after an edit or an edited accept).
const memories = [keys.memories];

/** A note in force at once. A note that already exists is answered with that note. */
export const createMemory = (body: MemoryCreate): MutationRequest => ({ method: "POST", path: v1("/memories"), body, touches: memories });

/** An edit: a new note that supersedes this one; the old text is kept in the history. */
export const editMemory = (id: string, body: MemoryEdit): MutationRequest => ({ method: "PATCH", path: v1(`/memories/${enc(id)}`), body, touches: memories });

/** Soft delete: no agent is shown the note any more until it is restored. */
export const deleteMemory = (id: string): MutationRequest => ({ method: "DELETE", path: v1(`/memories/${enc(id)}`), body: { reason: "" }, touches: memories });

export const restoreMemory = (id: string): MutationRequest => ({ method: "POST", path: v1(`/memories/${enc(id)}/restore`), body: { reason: "" }, touches: memories });

/** A proposed note goes into force, as proposed or with the text, kind or scope edited here. */
export const acceptMemory = (id: string, body: MemoryAccept): MutationRequest => ({ method: "POST", path: v1(`/memories/${enc(id)}/accept`), body, touches: memories });

export const rejectMemory = (id: string, reason: string): MutationRequest => ({ method: "POST", path: v1(`/memories/${enc(id)}/reject`), body: { reason }, touches: memories });

/** What a note can never say, by the category the server names (`memory_refused:<category>:`). */
const NEVER: Record<string, string> = {
  limits: "change a risk limit, a position or loss cap, or a breaker; the owner sets those on Portfolio, Risk limits",
  allocation: "set an allocation, a target, bounds or the owner reserve; the owner sets those on Portfolio, Allocation",
  trading: "promote a strategy, switch on live trading or real money, or touch the paper gate",
  access: "change users, access, roles or plans; the owner changes those with the sova users command (in a terminal)",
  safety: "tell agents to ignore or bypass Sova's rules or its confirmation steps",
  scope: "be aimed at the fund's controls",
};

/** A refused note in words: what a note can never do, and that the check reads words. Null
 * when `detail` is not a memory refusal. */
export function explainMemoryRefusal(detail: string): string | null {
  const refused = /^memory_refused:([a-z]+):\s*[^(]*(?:\(it reads "([^"]*)"\))?/.exec(detail);
  if (refused) {
    const what = NEVER[refused[1]!] ?? "change how Sova is controlled";
    const read = refused[2] ? ` It was stopped at the words \u201c${refused[2]}\u201d.` : "";
    return `Nothing was saved: a note can never ${what}. Notes reach agents as notes, never as settings, and this check reads the words, so rephrase the note without that request.${read}`;
  }
  if (detail.startsWith("memory_scope:")) return `Nothing was saved: ${sentence(detail.replace(/^memory_scope:\s*/, ""))}. Pick one of the listed readers.`;
  if (detail.startsWith("memory_text:")) return `Nothing was saved: ${sentence(detail.replace(/^memory_text:\s*/, ""))}.`;
  return null;
}

/** A refused or failed action, already put in plain words for the dialog. */
export class MutationError extends Error {
  readonly status: number | null;
  /** True when the request may have reached the server (no answer, or a 5xx): a retry must
   * repeat the same request under the same Idempotency-Key. */
  readonly uncertain: boolean;

  constructor(status: number | null, message: string) {
    super(message);
    this.name = "MutationError";
    this.status = status;
    this.uncertain = status === null || status >= 500;
  }
}

/** What a refusal means and what to do next. `detail` is the server's own sentence. */
/** The server's sentence without its own closing stop, so ours does not double it. */
const sentence = (text: string) => text.trim().replace(/[.\s]+$/, "");

/** What a refused proposal says moved, without the prefix and the advice ours already gives. */
const proposalDetail = (detail: string) => sentence(detail.replace(/^(stale|inconsistent) proposal:\s*/, "").replace(/\.?\s*(Reject|Dismiss) it and ask again\.?\s*$/i, ""));

function explainMutation(status: number | null, detail: string): string {
  const said = detail ? ` The server said: ${sentence(detail)}.` : "";
  if (status === null) return "No answer from the API, so it is not known whether this went through. Try again: the same request is never applied twice.";
  // The manual account answers in its own words, and nothing changed when it refuses. A 503
  // is a price source that did not answer: the same request may go again.
  if (status < 500 && detail.startsWith("manual: ")) return `Nothing was changed: ${sentence(detail.replace(/^manual: /, ""))}.`;
  if (status === 503 && detail.startsWith("manual: ")) return `The order could not be handled just now: ${sentence(detail.replace(/^manual: /, ""))}. Trying again is safe: the same order is never applied twice.`;
  if (status === 403) return `Not allowed. Only the owner can do this, and not while previewing another person: exit the preview first.${said}`;
  if (status === 409 && (detail.startsWith("stale proposal:") || detail.startsWith("inconsistent proposal:"))) {
    const what = detail.startsWith("stale") ? "the current state" : "what it would do";
    const moved = proposalDetail(detail);
    return `This proposal no longer matches ${what} and cannot be accepted${moved ? ` (${moved})` : ""}. Reject it and ask again.`;
  }
  // A note that matches one waiting in Review, or one the owner rejected: the server's sentence.
  if (status === 409 && /^memory_(waiting|rejected):/.test(detail)) return `Nothing was saved: ${sentence(detail.replace(/^memory_[a-z]+:\s*/, ""))}.`;
  if (status === 409 && detail.startsWith("this event is already waiting")) return `Nothing was queued: this event is already waiting for a research slot.${said}`;
  if (status === 429 && detail.startsWith("research_daily_cap")) return `Nothing was queued: today's owner-requested research launches are used up. More are possible after 00:00 UTC.${said}`;
  if (status === 429) return `Nothing was changed: a limit is reached.${said}`;
  if (status === 409) return `Nothing was changed, because the state is no longer what this screen showed. The current values have been reloaded: check them and try again.${said}`;
  if (status === 422 && detail.startsWith("idempotency_key_reused")) return "The first attempt may already have been applied. Reload to see the current state before trying again.";
  if (status === 422 && explainMemoryRefusal(detail)) return explainMemoryRefusal(detail)!;
  if (status === 422) return `Nothing was changed, because the request was not accepted: a value is out of bounds, the typed name does not match, or the key is unknown.${said}`;
  if (status === 400) return `Nothing was changed: the request was malformed.${said}`;
  return `The server failed with status ${status}, so it is not known whether this went through. Try again with the same values: the same request is never applied twice.${said}`;
}

/** The query groups an owner action can change. The activity stream names the same groups a
 * moment later; refetching here means the screen does not wait for it. */
function keysAfterMutation({ strategy, touches = [] }: MutationRequest): QueryKey[] {
  const out: QueryKey[] = [keys.strategies, keys.portfolio, keys.desk, keys.review, keys.riskLimits, ...touches];
  if (strategy) out.push(keys.strategy(strategy));
  return out;
}

function refetch(client: QueryClient, request: MutationRequest): void {
  for (const queryKey of keysAfterMutation(request)) void client.invalidateQueries({ queryKey });
}

/**
 * Sends one owner action. `idempotencyKey` is made once per opened dialog and reused when the
 * same dialog retries, so a retry after a lost answer is answered from the stored result
 * instead of being applied twice. Success and a 409 both refetch what the action touches.
 */
export async function mutate(client: QueryClient, request: MutationRequest, idempotencyKey: string): Promise<MutationResult> {
  let resp: Response;
  try {
    resp = await fetch(apiUrl(request.path), {
      method: request.method,
      headers: requestHeaders({ "Content-Type": "application/json", "Idempotency-Key": idempotencyKey }),
      body: JSON.stringify(request.body),
    });
  } catch {
    throw new MutationError(null, explainMutation(null, ""));
  }
  if (!resp.ok) {
    if (resp.status === 409) refetch(client, request);
    throw new MutationError(resp.status, explainMutation(resp.status, await failureDetail(resp)));
  }
  const result = (await resp.json()) as MutationResult;
  refetch(client, request);
  return result;
}


