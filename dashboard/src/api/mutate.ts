import type { QueryClient, QueryKey } from "@tanstack/react-query";
import { apiUrl, failureDetail, requestHeaders, v1 } from "./client";
import { keys } from "./queries";
import type { BoundsBody, MutationResult, ReasonBody, RiskLimitBody, TargetBody, ThemeMergeBody } from "./types";

/** One owner action: where it goes, what it says, and which strategy it touches. */
export interface MutationRequest {
  method: "POST" | "PUT";
  path: string;
  body: ReasonBody | TargetBody | BoundsBody | RiskLimitBody | ThemeMergeBody;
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

/** A refused or failed action, already put in plain words for the dialog. */
class MutationError extends Error {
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
function explainMutation(status: number | null, detail: string): string {
  const said = detail ? ` The server said: ${detail}.` : "";
  if (status === null) return "No answer from the API, so it is not known whether this went through. Try again: the same request is never applied twice.";
  if (status === 403) return `Not allowed. Only the owner can do this, and not while previewing another person: exit the preview first.${said}`;
  if (status === 409) return `Nothing was changed, because the state is no longer what this screen showed. The current values have been reloaded: check them and try again.${said}`;
  if (status === 422 && detail.startsWith("idempotency_key_reused")) return "The first attempt may already have been applied. Reload to see the current state before trying again.";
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


