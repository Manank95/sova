import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { mutate, queueResearch } from "../../api/mutate";
import { Button, ConfirmDialog, useToast } from "../../ui";
import { canControl } from "../controls";
import { useMe } from "../MeContext";
import { ResearchRun } from "./ResearchRun";

/** What queueing research does and what may still stop it (sova/api/v1/research.py). */
const RESEARCH_WORDS =
  "Puts this event at the front of the research queue. The worker runs a research swarm on it in its next intelligence pass, and the swarm's model calls are paid from today's model budget. The worker may still not run it, and the run then says why: an event that repeats a storyline researched recently (within 24 hours unless configured otherwise) is skipped, a request that waits too long expires (36 hours unless configured otherwise), and nothing runs once the daily budget is used up.";

/**
 * The owner's "research this event" control in the event drawer: a button, a confirm dialog
 * with a reason, then the run's live state. Absent for anyone but the owner acting as
 * themselves.
 */
export function QueueResearch({ eventId }: { eventId: string }) {
  const me = useMe();
  const client = useQueryClient();
  const toast = useToast();
  const [asking, setAsking] = useState(false);
  const [runId, setRunId] = useState<string | null>(null);
  if (!canControl(me)) return null;
  return (
    <div className="flex flex-col items-start gap-1.5">
      {runId ? <ResearchRun id={runId} /> : <Button onClick={() => setAsking(true)}>Queue research</Button>}
      {asking && (
        <ConfirmDialog
          open
          onOpenChange={(open) => !open && setAsking(false)}
          title="Queue research on this event"
          description={RESEARCH_WORDS}
          confirmLabel="Queue research"
          onConfirm={async (reason, attemptKey) => {
            const result = await mutate(client, queueResearch(eventId, reason), attemptKey);
            setRunId(result.detail);
            toast(result.replayed ? `Research was already queued (audit entry ${result.audit_id})` : `Research queued. Audit entry ${result.audit_id}.`);
          }}
        />
      )}
    </div>
  );
}
