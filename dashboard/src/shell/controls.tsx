import { useQueryClient } from "@tanstack/react-query";
import { createContext, lazy, Suspense, useContext, useMemo, useState, type ReactNode } from "react";
import { mutate, type MutationRequest } from "../api/mutate";
import type { Me, MutationResult } from "../api/types";
import { useToast } from "../ui";
import { useMe } from "./MeContext";

export type StrategyActionKind = "pause" | "resume" | "flatten" | "target";

export interface StrategyAction {
  kind: StrategyActionKind;
  key: string;
}

/** Owner controls exist only for an admin acting as themselves; the server enforces the same. */
export function canControl(me: Me): boolean {
  return me.is_admin && !me.viewing_as;
}

const ActionContext = createContext<((action: StrategyAction) => void) | null>(null);

/** Opens the confirm dialog for an owner action. Buttons and the palette both come here, so
 * there is one dialog and nothing acts without it. */
export function useStrategyAction(): (action: StrategyAction) => void {
  const open = useContext(ActionContext);
  if (!open) throw new Error("useStrategyAction is only available inside the shell");
  return open;
}

/** Sends an owner action and confirms it with a toast in the action's own words. `done` may
 * read the result, to say what the server reports it did. */
export function useControl(): (request: MutationRequest, attemptKey: string, done: string | ((result: MutationResult) => string)) => Promise<void> {
  const client = useQueryClient();
  const toast = useToast();
  return async (request, attemptKey, done) => {
    const result = await mutate(client, request, attemptKey);
    // A plain label gets the server's own note after it (a pro-rata scale-down, say); a
    // summary built from the result already says what happened.
    const text = typeof done === "string" ? (result.detail ? `${done}. ${result.detail}` : done) : done(result);
    toast(result.replayed ? `${text} (already recorded as audit entry ${result.audit_id})` : `${text}. Audit entry ${result.audit_id}.`);
  };
}

const ControlDialog = lazy(() => import("./controlDialogs"));

/** Holds the one owner-action dialog of the app. Renders nothing for anyone but the owner. */
export function ControlsProvider({ children }: { children: ReactNode }) {
  const me = useMe();
  const [action, setAction] = useState<StrategyAction | null>(null);
  const allowed = canControl(me);
  const open = useMemo(() => (next: StrategyAction) => (allowed ? setAction(next) : undefined), [allowed]);
  const close = () => setAction(null);
  return (
    <ActionContext value={open}>
      {children}
      {allowed && action && (
        <Suspense fallback={null}>
          <ControlDialog action={action} onClose={close} />
        </Suspense>
      )}
    </ActionContext>
  );
}
