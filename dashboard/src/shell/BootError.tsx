import { useState, type FormEvent } from "react";
import { getViewAs, setApiToken } from "../api/client";
import { explainError, isUnauthorized } from "../api/errors";
import { Button, ErrorState } from "../ui";
import { useViewAs } from "./UserMenu";

interface BootErrorProps {
  error: unknown;
  onRetry: () => void;
}

/** The shell could not learn who is signed in: say why, and offer the fix that applies. */
export function BootError({ error, onRetry }: BootErrorProps) {
  const [token, setToken] = useState("");
  const viewAs = useViewAs();
  const submit = (event: FormEvent) => {
    event.preventDefault();
    setApiToken(token.trim() || null);
    onRetry();
  };
  return (
    <main className="flex min-h-dvh items-start justify-center bg-bg p-6 pt-[15dvh]">
      <div className="rounded-panel border border-line bg-surface">
        <ErrorState explanation={explainError(error, "Your account")} onRetry={isUnauthorized(error) ? undefined : onRetry}>
          {isUnauthorized(error) && (
            <form onSubmit={submit} className="mt-2 flex flex-wrap items-end gap-2">
              <label className="flex flex-col gap-1 text-ui font-semibold">
                API token
                <input
                  type="password"
                  autoComplete="off"
                  required
                  value={token}
                  onChange={(event) => setToken(event.target.value)}
                  className="h-control w-64 rounded-control border border-line bg-bg px-2 font-normal text-text"
                />
              </label>
              <Button type="submit" variant="primary">
                Use token
              </Button>
              <p className="m-0 w-full text-data text-muted">Kept for this browser tab only.</p>
            </form>
          )}
          {getViewAs() && (
            <Button className="mt-2" onClick={() => viewAs(null)}>
              Exit preview
            </Button>
          )}
        </ErrorState>
      </div>
    </main>
  );
}
