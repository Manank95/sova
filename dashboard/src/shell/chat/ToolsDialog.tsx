import { useQuery } from "@tanstack/react-query";
import { chatToolsQuery } from "../../api/chat";
import { explainError } from "../../api/errors";
import type { ChatTier } from "../../api/types";
import { humanize } from "../../lib/format";
import { Dialog, ErrorState, SkeletonRows } from "../../ui";

const TIERS: readonly { tier: ChatTier; title: string; effect: string }[] = [
  { tier: "read", title: "Read", effect: "Looks things up. Changes nothing; answers cite the rows that were read." },
  { tier: "propose", title: "Propose", effect: "Drafts an action for you. Nothing happens until you confirm it, here or in Review." },
  { tier: "launch", title: "Launch", effect: "Asks to queue research for the worker. It is queued only after you press the confirmation." },
];

/** The rules the server enforces on every turn (sova/chat/policy.py), in plain words. */
const RULES: readonly string[] = [
  "Chat never changes anything itself; it drafts, you confirm. Risk limits and allocation bounds cannot be drafted at all.",
  "Once the assistant has read fetched text in a turn (news, a report, an analysis), it cannot draft an action or ask for a launch in that same turn. Ask again in a new message.",
  "At most one proposal is drafted per turn.",
  "A research launch never runs in the turn that asked for it. It runs only if your very next message is the confirmation button, within 30 minutes; any other message drops it.",
];

/** The rule of the memory tool, listed only when the plan offers it (M4). */
const MEMORY_RULE = "Asked to remember something, the assistant proposes a note. No agent reads it until you accept it in Review, it counts as the turn's one proposal, and a note can never change limits, allocations, trading or access.";

/** "What chat can do": the tools this viewer's chat may use, by tier, and the rules around them. */
export function ToolsDialog({ onClose }: { onClose: () => void }) {
  const { data, error, isPending, refetch } = useQuery(chatToolsQuery);
  const rules = data?.some((tool) => tool.name === "propose_memory") ? [...RULES, MEMORY_RULE] : RULES;
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()} title="What chat can do" description="The tools your plan gives the assistant, and the rules the server holds it to.">
      <div className="flex flex-col gap-4 p-pad">
        <ul className="m-0 flex list-disc flex-col gap-1 pl-5 text-ui">
          {rules.map((rule) => (
            <li key={rule}>{rule}</li>
          ))}
        </ul>
        {isPending && <SkeletonRows rows={4} label="Loading the tools" />}
        {error && <ErrorState compact explanation={explainError(error, "The tool list")} onRetry={() => void refetch()} />}
        {data &&
          TIERS.map(({ tier, title, effect }) => {
            const tools = data.filter((tool) => tool.tier === tier);
            return (
              <section key={tier} aria-label={`${title} tools`}>
                <h3 className="m-0 text-ui font-semibold">
                  {title} <span className="font-normal text-muted">({tools.length})</span>
                </h3>
                <p className="m-0 text-data text-muted">{tools.length > 0 ? effect : `Not available on your plan. ${effect}`}</p>
                <dl className="m-0 mt-1 grid grid-cols-1 gap-x-3 gap-y-1 text-data sm:grid-cols-[max-content_minmax(0,1fr)]">
                  {tools.map((tool) => (
                    <div key={tool.name} className="contents">
                      <dt className="font-data">{humanize(tool.name)}</dt>
                      <dd className="m-0 text-muted [overflow-wrap:anywhere]">
                        {tool.description}
                        {tool.untrusted_output && " Returns fetched text."}
                      </dd>
                    </div>
                  ))}
                </dl>
              </section>
            );
          })}
      </div>
    </Dialog>
  );
}
