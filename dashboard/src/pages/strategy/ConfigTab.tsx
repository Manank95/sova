import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { explainError } from "../../api/errors";
import { openProposalsQuery, strategyConfigQuery } from "../../api/queries";
import { formatStamp, humanize } from "../../lib/format";
import { canControl } from "../../shell/controls";
import { useMe } from "../../shell/MeContext";
import { Badge, EmptyState, ErrorState, KeyValueTree, Panel, SkeletonRows } from "../../ui";
import { ChangeDiff } from "../shared/ChangeDiff";

/** Parameter changes the weekly review proposed for this strategy and that wait in Review (M5).
 * The owner's: absent for anyone else, and while previewing. */
function PendingParams({ strategy }: { strategy: string }) {
  const me = useMe();
  const owner = canControl(me);
  // The waiting proposals, asked for on their own: the newest-200 list of every state could
  // have dropped an old open one.
  const { data } = useQuery({ ...openProposalsQuery, enabled: owner });
  if (!owner || !data) return null;
  const waiting = data.items.filter((proposal) => proposal.kind === "param" && proposal.status === "proposed" && proposal.review?.strategy === strategy);
  if (waiting.length === 0) return null;
  return (
    <div role="region" aria-label="Proposed changes waiting in Review" className="lg:col-span-2">
    <Panel title="Proposed changes waiting in Review" meta={String(waiting.length)}>
      <ul className="m-0 flex list-none flex-col gap-2 p-0">
        {waiting.map((proposal) => {
          const review = proposal.review!;
          return (
            <li key={proposal.id} data-pending={proposal.id} className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-ui">
              <span className="font-data">
                {review.key}: {review.current ?? "not set"} → {review.proposed ?? "?"}
              </span>
              {proposal.stale && <Badge tone="signal">Stale</Badge>}
              <span className="text-muted">{review.evaluation?.evaluated ? review.evaluation.verdict : `not measured${review.evaluation?.reason ? `: ${review.evaluation.reason}` : ""}`}</span>
              <span className="text-muted">drafted {formatStamp(proposal.created_at)}</span>
            </li>
          );
        })}
      </ul>
      <p className="m-0 mt-2 text-data text-muted">
        Nothing above is in force. Decide each in{" "}
        <Link to="/review" search={{ tab: "tuning" }} className="underline underline-offset-2 hover:text-text">
          Review, Parameters &amp; allocation
        </Link>
        .
      </p>
    </Panel>
    </div>
  );
}

/** The values the strategy runs on now, and every audited change to them. */
export function ConfigTab({ strategy }: { strategy: string }) {
  const { data, error, isPending, refetch } = useQuery(strategyConfigQuery(strategy));
  if (isPending) return <SkeletonRows rows={6} label="Loading the configuration" />;
  if (error) return <ErrorState compact explanation={explainError(error, "The configuration")} onRetry={() => void refetch()} />;
  return (
    <div className="grid items-start gap-gap lg:grid-cols-2">
      <PendingParams strategy={strategy} />
      <Panel title="Current values" meta={`${Object.keys(data.config).length} settings`}>
        <KeyValueTree value={data.config} label="Configuration" />
      </Panel>
      <Panel title="Change history" meta={data.history.length > 0 ? String(data.history.length) : undefined}>
        {data.history.length === 0 ? (
          <EmptyState compact title="No audited change yet">
            Changes to this strategy's status or parameters are listed here with who made them and why.
          </EmptyState>
        ) : (
          <ol className="m-0 flex list-none flex-col gap-3 p-0">
            {data.history.map((change) => (
              <li key={change.audit_id} className="flex flex-col gap-0.5 border-b border-line pb-3 last:border-b-0 last:pb-0">
                <p className="m-0 text-ui">
                  {humanize(change.action)} <span className="text-muted">by {change.actor ?? "the system"}, {formatStamp(change.at)}</span>
                </p>
                <ChangeDiff before={change.before} after={change.after} />
                {change.reason && <p className="m-0 text-data break-words text-muted">Reason: {change.reason}</p>}
              </li>
            ))}
          </ol>
        )}
      </Panel>
    </div>
  );
}
