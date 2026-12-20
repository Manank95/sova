import { useId, useState } from "react";
import type { HistoryLink } from "../../api/types";
import { formatDate } from "../../lib/format";
import { useChainParam } from "../../shell/audit/chainRef";
import { Untrusted } from "../../ui";
import { InjectionFlag } from "../news/marks";

const SHOWN = 6;

/** Older events the analysis named as a cause or precedent, each with the lesson it drew.
 * A title is a fetched headline and a lesson is model-written: both text only. */
function Entry({ link }: { link: HistoryLink }) {
  const chain = useChainParam();
  const flagId = useId();
  const flagged = link.event.needs_human_review;
  const when = link.event.occurred_at ?? link.event.discovered_at;
  return (
    <li className="flex flex-col items-start gap-0.5 py-1.5 first:pt-0 last:pb-0">
      <button type="button" aria-describedby={flagged ? flagId : undefined} onClick={() => chain.open("event", link.event.id)} className="inline-flex min-h-8 items-center text-left text-ui [overflow-wrap:anywhere] underline decoration-line underline-offset-2 hover:decoration-text sm:min-h-0">
        <Untrusted>{link.event.title}</Untrusted>
      </button>
      {flagged && <InjectionFlag id={flagId} />}
      {when && <span className="font-data text-data text-muted">{formatDate(when)}</span>}
      {link.lesson && <p className="m-0 text-ui break-words text-muted">{link.lesson}</p>}
    </li>
  );
}

export function History({ links }: { links: readonly HistoryLink[] }) {
  const [all, setAll] = useState(false);
  const shown = all ? links : links.slice(0, SHOWN);
  return (
    <div className="flex flex-col gap-2">
      <ul aria-label="History links" className="m-0 flex list-none flex-col divide-y divide-line p-0">
        {shown.map((link) => (
          <Entry key={link.event.id} link={link} />
        ))}
      </ul>
      {links.length > SHOWN && (
        <button type="button" aria-expanded={all} onClick={() => setAll((open) => !open)} className="inline-flex min-h-8 items-center self-start text-data text-accent underline underline-offset-2 sm:min-h-0">
          {all ? "Show fewer" : `Show all ${links.length} history links`}
        </button>
      )}
    </div>
  );
}
