import { useId } from "react";
import { formatSpan } from "../../lib/format";
import { useNow } from "../../lib/useNow";
import { Button, Icon, InjectionFlag, Untrusted } from "../../ui";

/** How long the server keeps a launch waiting for its confirmation (sova/chat/policy.py). */
const LIFE_MS = 30 * 60_000;

interface LaunchCardProps {
  /** The server's one-line description of what would be queued. It can quote a headline. */
  summary: string;
  /** Epoch ms when the launch was asked for. */
  since: number;
  /** False once another message was sent, or it was confirmed: the server has dropped it. */
  active: boolean;
  /** The event behind the summary was flagged by triage as a possible injected instruction. */
  flagged?: boolean;
  onConfirm: () => void;
}

/**
 * A research launch the assistant asked for. It never runs in the turn that asked: it runs
 * only if the very next message is this button's confirmation. The card says what that
 * costs and what drops it. Once it is no longer waiting (confirmed, or another message came
 * first) it is gone: the server has dropped it.
 */
export function LaunchCard({ summary, since, active, flagged = false, onConfirm }: LaunchCardProps) {
  // The clock ticks every second, so the button turns off the moment the request expires.
  const left = since + LIFE_MS - useNow();
  const flagId = useId();
  if (!active) return null;
  const expired = left <= 0;
  return (
    <section aria-label="Research launch waiting for confirmation" data-launch={expired ? "expired" : "pending"} className="flex min-w-0 flex-col gap-1.5 rounded-panel border border-line bg-surface p-pad">
      <p className="m-0 flex items-start gap-1.5 text-ui font-semibold">
        <Icon name="clock" className="mt-0.5 shrink-0 text-muted" />
        <span className="min-w-0 [overflow-wrap:anywhere]">
          Queue research{summary && ": "}
          {summary && <Untrusted className="font-normal">{summary}</Untrusted>}
        </span>
      </p>
      {flagged && (
        <p className="m-0">
          <InjectionFlag id={flagId} />
        </p>
      )}
      <p className="m-0 text-ui">
        Nothing is queued yet. If you confirm, a research swarm on this event joins the worker's queue and its model calls are paid from today's model budget. Sending any other message instead drops this request.
      </p>
      <p className="m-0 text-data text-muted">{expired ? "This confirmation has expired; ask again to get a new one." : `This confirmation expires in ${formatSpan(left)}.`}</p>
      <div>
        <Button variant="primary" disabled={expired} aria-describedby={flagged ? flagId : undefined} onClick={onConfirm}>
          Queue research
        </Button>
      </div>
    </section>
  );
}
