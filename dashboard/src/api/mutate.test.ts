import { QueryClient } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { acceptProposal, mutate, pauseStrategy, setBounds, setRiskLimit } from "./mutate";

function respond(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

afterEach(() => vi.unstubAllGlobals());

describe("mutate", () => {
  it("sends the body and the Idempotency-Key, and refetches what the action touches", async () => {
    const calls: { url: string; init: RequestInit }[] = [];
    vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
      calls.push({ url, init });
      return respond(200, { ok: true, audit_id: 7, detail: "call_follower: paper -> paused", replayed: false });
    });
    const client = new QueryClient();
    const invalidated: unknown[] = [];
    vi.spyOn(client, "invalidateQueries").mockImplementation(async (filters) => void invalidated.push(filters?.queryKey));

    const result = await mutate(client, pauseStrategy("call_follower", "earnings week"), "attempt-1");

    expect(result.audit_id).toBe(7);
    expect(calls[0]!.url).toBe("/api/v1/strategies/call_follower/pause");
    expect(calls[0]!.init.method).toBe("POST");
    expect((calls[0]!.init.headers as Record<string, string>)["Idempotency-Key"]).toBe("attempt-1");
    expect(JSON.parse(String(calls[0]!.init.body))).toEqual({ reason: "earnings week" });
    expect(invalidated).toEqual([["strategies"], ["portfolio"], ["desk"], ["review"], ["risk-limits"], ["strategy", "call_follower"]]);
  });

  it("reuses the same key when the same attempt is retried after a lost answer", async () => {
    const keys: string[] = [];
    let first = true;
    vi.stubGlobal("fetch", async (_url: string, init: RequestInit) => {
      keys.push((init.headers as Record<string, string>)["Idempotency-Key"]!);
      if (first) {
        first = false;
        throw new TypeError("fetch failed");
      }
      return respond(200, { ok: true, audit_id: 9, replayed: true });
    });
    const client = new QueryClient();
    const request = pauseStrategy("call_follower", "earnings week");
    await expect(mutate(client, request, "attempt-2")).rejects.toMatchObject({ status: null });
    const result = await mutate(client, request, "attempt-2");
    expect(result.replayed).toBe(true);
    expect(keys).toEqual(["attempt-2", "attempt-2"]);
  });

  it("turns a 409 into plain words, quotes the server, and refetches so the screen shows the new values", async () => {
    vi.stubGlobal("fetch", async () => respond(409, { detail: "the bounds are 0..40 now, not what this screen showed" }));
    const client = new QueryClient();
    const spy = vi.spyOn(client, "invalidateQueries").mockResolvedValue();
    const request = setBounds("momentum_us", { min_pct: 0, max_pct: 20, expected: { min_pct: 0, max_pct: 10, loss_limit_pct: null, profit_limit_pct: null }, confirm: "momentum_us", reason: "more room" });
    const error = await mutate(client, request, "attempt-3").catch((caught: unknown) => caught);
    expect(error).toMatchObject({ name: "MutationError", status: 409 });
    expect((error as Error).message).toMatch(/Nothing was changed, because the state is no longer what this screen showed/);
    expect((error as Error).message).toContain("the bounds are 0..40 now");
    expect(spy).toHaveBeenCalledWith({ queryKey: ["strategy", "momentum_us"] });
  });

  it("does not refetch after a refusal that changed nothing on the server", async () => {
    vi.stubGlobal("fetch", async () => respond(422, { detail: "type the strategy key to confirm" }));
    const client = new QueryClient();
    const spy = vi.spyOn(client, "invalidateQueries").mockResolvedValue();
    await expect(mutate(client, pauseStrategy("a", "why not"), "attempt-4")).rejects.toMatchObject({ status: 422 });
    expect(spy).not.toHaveBeenCalled();
  });
});

describe("what a refusal says", () => {
  /** The message the dialog shows for an answer with this status and detail. */
  async function said(status: number | null, detail = ""): Promise<string> {
    vi.stubGlobal("fetch", async () => {
      if (status === null) throw new TypeError("fetch failed");
      return respond(status, { detail });
    });
    const client = new QueryClient();
    vi.spyOn(client, "invalidateQueries").mockResolvedValue();
    const error = await mutate(client, pauseStrategy("a", "why not"), "attempt-x").catch((caught: unknown) => caught);
    return (error as Error).message;
  }

  it("explains each status the controls can answer with", async () => {
    expect(await said(403)).toMatch(/Only the owner can do this, and not while previewing/);
    expect(await said(409)).toMatch(/current values have been reloaded/);
    expect(await said(422)).toMatch(/out of bounds, the typed name does not match, or the key is unknown/);
    expect(await said(null)).toMatch(/never applied twice/);
    expect(await said(500, "boom")).toMatch(/status 500, so it is not known whether this went through.*boom/);
  });

  it("treats a reused Idempotency-Key as possibly applied, not as a validation error", async () => {
    expect(await said(422, "idempotency_key_reused: this key was used for a different request")).toBe(
      "The first attempt may already have been applied. Reload to see the current state before trying again.",
    );
  });
});

describe("an action without a strategy", () => {
  it("refetches the shared groups only", async () => {
    vi.stubGlobal("fetch", async () => respond(200, { ok: true, audit_id: 3 }));
    const client = new QueryClient();
    const invalidated: unknown[] = [];
    vi.spyOn(client, "invalidateQueries").mockImplementation(async (filters) => void invalidated.push(filters?.queryKey));
    await mutate(client, setRiskLimit("max_position_pct", { value: 8, portfolio_scope: "global", expected: null, confirm: "max_position_pct", reason: "tighter" }), "attempt-5");
    expect(invalidated).toEqual([["strategies"], ["portfolio"], ["desk"], ["review"], ["risk-limits"]]);
  });

  it("marks no-answer and 5xx failures as uncertain, refusals as certain", async () => {
    const client = new QueryClient();
    const request = pauseStrategy("a", "why not");
    vi.stubGlobal("fetch", async () => respond(503, { detail: "db down" }));
    await expect(mutate(client, request, "k-1")).rejects.toMatchObject({ uncertain: true, status: 503 });
    vi.stubGlobal("fetch", async () => respond(409, { detail: "x" }));
    await expect(mutate(client, request, "k-2")).rejects.toMatchObject({ uncertain: false });
  });
});

describe("a refused proposal", () => {
  const refuse = async (detail: string) => {
    vi.stubGlobal("fetch", async () => respond(409, { detail }));
    return mutate(new QueryClient(), acceptProposal("pr-1", "agreed"), "attempt-1").then(
      () => "",
      (error: Error) => error.message,
    );
  };

  it("says a stale one cannot be accepted, once, with what moved", async () => {
    const message = await refuse("stale proposal: the state it was drafted against has changed (status: 'paper' -> 'paused'). Reject it and ask again.");
    expect(message).toBe("This proposal no longer matches the current state and cannot be accepted (the state it was drafted against has changed (status: 'paper' -> 'paused')). Reject it and ask again.");
    expect(message).not.toContain("..");
  });

  it("says an inconsistent one no longer matches what it would do", async () => {
    const message = await refuse("inconsistent proposal: the stored request does not match its payload.");
    expect(message).toBe("This proposal no longer matches what it would do and cannot be accepted (the stored request does not match its payload). Reject it and ask again.");
  });

  it("never doubles the server's closing stop", async () => {
    expect(await refuse("this event is already waiting for a research slot (run r-1).")).not.toContain("..");
  });
});
