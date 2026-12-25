import { useQuery } from "@tanstack/react-query";
import { useId } from "react";
import { explainError } from "../../api/errors";
import { predictionQuery } from "../../api/intel";
import type { PredictionDetail } from "../../api/types";
import { formatPct, formatStamp, humanize } from "../../lib/format";
import { horizonText } from "../../pages/calls/horizon";
import { InjectionFlag, ThemeChip } from "../../pages/news/marks";
import { useNow } from "../../lib/useNow";
import { ErrorState, SkeletonRows, Untrusted } from "../../ui";
import { OpenInGraph } from "../../pages/shared/OpenInGraph";
import { useChainParam } from "./chainRef";

const LABEL = "m-0 text-data text-muted";
const TEXT = "m-0 text-ui break-words whitespace-pre-line";

function Countdown({ detail }: { detail: PredictionDetail }) {
  const now = useNow();
  return <>{horizonText(detail.horizon_end, now)}</>;
}

function outcomeLine(outcome: Record<string, unknown>): string | null {
  if (typeof outcome.error === "string") return `Could not be scored: ${outcome.error}`;
  const parts: string[] = [];
  if (typeof outcome.p_start === "number" && typeof outcome.p_end === "number") parts.push(`price ${outcome.p_start} to ${outcome.p_end}`);
  if (typeof outcome.return_pct === "number") parts.push(`move ${outcome.return_pct >= 0 ? "+" : "\u2212"}${formatPct(outcome.return_pct, 2)}`);
  if (typeof outcome.range_pct === "number") parts.push(`range ${formatPct(outcome.range_pct, 2)}`);
  if (typeof outcome.magnitude_in_band === "boolean") parts.push(outcome.magnitude_in_band ? "inside the stated band" : "outside the stated band");
  if (typeof outcome.scored_with === "string") parts.push(`scored with ${outcome.scored_with}`);
  return parts.length > 0 ? parts.join(", ") : null;
}

/**
 * The call in full, from `/predictions/{id}`: why the agent made it, what would prove it
 * wrong, the events it cited and how it was scored. All of the prose is model-written and
 * quotes headlines, so it is shown as text.
 */
export function PredictionMore({ id }: { id: string }) {
  const chain = useChainParam();
  const flagId = useId();
  const { data, error, isPending, refetch } = useQuery(predictionQuery(id));
  if (isPending) return <SkeletonRows rows={3} label="Loading the call" />;
  if (error) return <ErrorState compact explanation={explainError(error, "The call's detail")} onRetry={() => void refetch()} />;
  const outcome = outcomeLine(data.outcome ?? {});
  const evidence = data.evidence ?? [];
  return (
    <div data-detail="prediction" className="mt-2 flex flex-col gap-3 border-t border-line pt-3">
      {data.status === "open" && (
        <p className="m-0 font-data text-data">
          Due <Countdown detail={data} />
        </p>
      )}
      {data.theme && (
        <p className="m-0 flex flex-wrap items-center gap-1.5 text-data text-muted">
          Made for the theme <ThemeChip theme={data.theme} />
        </p>
      )}
      {data.rationale && (
        <div>
          <p className={LABEL}>Rationale</p>
          <p className={TEXT}>{data.rationale}</p>
        </div>
      )}
      {data.falsifier && (
        <div>
          <p className={LABEL}>What would prove it wrong</p>
          <p className={TEXT}>{data.falsifier}</p>
        </div>
      )}
      {data.base_rate_note && (
        <div>
          <p className={LABEL}>How often this happens anyway</p>
          <p className={TEXT}>{data.base_rate_note}</p>
        </div>
      )}
      {outcome && (
        <div>
          <p className={LABEL}>Outcome{data.scored_at ? `, scored ${formatStamp(data.scored_at)}` : ""}</p>
          <p className="m-0 font-data text-data break-words">{outcome}</p>
        </div>
      )}
      {evidence.length > 0 && (
        <div>
          <p className={LABEL}>News it relied on</p>
          <ul className="m-0 flex list-none flex-col gap-1 p-0">
            {evidence.map((event) => (
              <li key={event.id} className="flex flex-col items-start gap-0.5">
                <button type="button" aria-describedby={event.needs_human_review ? `${flagId}-${event.id}` : undefined} onClick={() => chain.open("event", event.id)} className="text-left text-ui [overflow-wrap:anywhere] underline decoration-line underline-offset-2 hover:decoration-text">
                  <Untrusted>{event.title}</Untrusted>
                </button>
                {event.needs_human_review && <InjectionFlag id={`${flagId}-${event.id}`} />}
              </li>
            ))}
          </ul>
        </div>
      )}
      {(data.withheld ?? []).length > 0 && <p className={LABEL}>Not part of your access: {(data.withheld ?? []).map(humanize).join(", ")}.</p>}
      <OpenInGraph type="prediction" id={id} className="self-start" />
    </div>
  );
}
