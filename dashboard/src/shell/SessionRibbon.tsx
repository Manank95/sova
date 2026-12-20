import { useQuery } from "@tanstack/react-query";
import { sessionsQuery } from "../api/queries";
import type { MarketSession } from "../api/types";
import { formatDayClock, formatSpan } from "../lib/format";
import { useNow } from "../lib/useNow";
import { Menu, MenuNote, StatusDot, Tooltip } from "../ui";

/** Shown inline, in this order; every other market folds into "+n more". */
const LEAD = ["US", "NSE", "CRYPTO", "FX"];
const SHORT: Record<string, string> = { CRYPTO: "Crypto", CME_ENERGY: "CME energy" };

const shortName = (session: MarketSession) => SHORT[session.market] ?? session.market;

/** "opens in 6h 12m" / "closes in 2h 40m": the verb states open or closed in words. */
function phase(session: MarketSession, now: number): string {
  if (session.open === null || session.open === undefined) return "hours unknown";
  const next = session.open ? session.next_close : session.next_open;
  if (!next) return session.open ? "open" : "closed";
  return `${session.open ? "closes" : "opens"} in ${formatSpan(new Date(next).getTime() - now)}`;
}

function detail(session: MarketSession): string {
  const next = session.open ? session.next_close : session.next_open;
  const parts = [session.label];
  if (next) parts.push(`${session.open ? "closes" : "opens"} ${formatDayClock(next)} your time`);
  if (session.note) parts.push(session.note);
  if (session.error) parts.push(session.error);
  return parts.join(". ");
}

function Dot({ session }: { session: MarketSession }) {
  if (session.open === null || session.open === undefined) {
    return <StatusDot tone="neutral" shape="partial" label="hours unknown" />;
  }
  return session.open ? <StatusDot tone="gain" shape="on" label="open" /> : <StatusDot tone="neutral" shape="idle" label="closed" />;
}

/** Market sessions with a live countdown to the next open or close, in local time. */
export function SessionRibbon() {
  const { data, isError } = useQuery(sessionsQuery);
  const now = useNow();
  if (isError) return <span className="text-data text-muted">Market hours unavailable</span>;
  if (!data) return null;

  const lead = LEAD.flatMap((market) => data.filter((session) => session.market === market));
  const folded = data.filter((session) => !LEAD.includes(session.market));

  return (
    <ul aria-label="Market sessions" className="m-0 flex list-none items-center gap-4 p-0 font-data text-data whitespace-nowrap">
      {lead.map((session) => (
        <li key={session.market}>
          <Tooltip content={detail(session)}>
            <span tabIndex={0} className="inline-flex items-center gap-1.5 rounded-cell">
              <Dot session={session} />
              <span className="font-ui font-semibold">{shortName(session)}</span>
              <span className="text-muted">{phase(session, now)}</span>
            </span>
          </Tooltip>
        </li>
      ))}
      {folded.length > 0 && (
        <li>
          <Menu
            trigger={
              <button type="button" className="rounded-cell text-muted underline underline-offset-2 hover:text-text">
                +{folded.length} more
              </button>
            }
          >
            {folded.map((session) => (
              <MenuNote key={session.market}>
                <span className="flex items-center gap-1.5 text-text">
                  <Dot session={session} />
                  <span className="font-semibold">{shortName(session)}</span>
                  <span className="text-muted">{phase(session, now)}</span>
                </span>
              </MenuNote>
            ))}
          </Menu>
        </li>
      )}
    </ul>
  );
}
