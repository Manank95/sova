import { useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { MANUAL } from "../../api/manual";
import { mutate, MutationError, type MutationRequest } from "../../api/mutate";
import type { MutationResult } from "../../api/types";

interface Handlers {
  onDone: (result: MutationResult) => void;
  /** The server said no: nothing was applied. Without it, the reason is only in `failure`. */
  onRefused?: (message: string) => void;
}

export interface Attempt {
  send: (request: MutationRequest) => Promise<void>;
  /** Repeats the request that got no answer. */
  retry: () => Promise<void>;
  /** Gives up on it: its result is read from the account instead. */
  reset: () => void;
  state: "idle" | "working";
  failure: string | null;
  /** A request got no answer and may have gone through: only `retry` and `reset` are left. */
  locked: boolean;
}

/** An answer that says nothing about a request sent before it: no answer, a server failure, a
 * login that ran out, or the first request still at work. */
function saysNothing(error: unknown, retrying: boolean): boolean {
  if (!(error instanceof MutationError)) return true;
  if (error.uncertain) return true;
  return retrying && (error.status === 401 || error.status === 403 || error.message.includes("still in progress"));
}

/**
 * Sends one request of the manual account at a time. A request without an answer may have
 * gone through: until it is answered it can only be repeated as it was, under the same key,
 * and the server applies it at most once. The key is dropped only on a success or a refusal,
 * which the server gives after looking the key up.
 */
export function useAttempt({ onDone, onRefused }: Handlers): Attempt {
  const client = useQueryClient();
  const pending = useRef<{ key: string; request: MutationRequest } | null>(null);
  const busy = useRef(false);
  const [state, setState] = useState<"idle" | "working">("idle");
  const [failure, setFailure] = useState<string | null>(null);
  const [locked, setLocked] = useState(false);
  const clear = () => {
    pending.current = null;
    setFailure(null);
    setLocked(false);
  };
  const run = async (attempt: { key: string; request: MutationRequest }, retrying: boolean) => {
    if (busy.current) return;
    busy.current = true;
    pending.current = attempt;
    setState("working");
    setFailure(null);
    try {
      const result = await mutate(client, attempt.request, attempt.key);
      clear();
      onDone(result);
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      const open = saysNothing(error, retrying);
      if (!open) pending.current = null;
      setLocked(open);
      if (!open && onRefused) onRefused(message);
      else setFailure(message);
    } finally {
      busy.current = false;
      setState("idle");
    }
  };
  return {
    send: async (request) => {
      if (!pending.current) await run({ key: crypto.randomUUID(), request }, false);
    },
    retry: async () => {
      if (pending.current) await run(pending.current, true);
    },
    reset: () => {
      clear();
      void client.invalidateQueries({ queryKey: MANUAL });
    },
    state,
    failure,
    locked,
  };
}
