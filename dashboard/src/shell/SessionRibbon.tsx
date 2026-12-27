import { useQuery } from "@tanstack/react-query";
import { sessionsQuery } from "../api/queries";
import type { MarketSession } from "../api/types";
import { formatDayClock, formatSpan } from "../lib/format";
import { useNow } from "../lib/useNow";
import { IndexRows } from "./IndexCloses";
import { Icon, Menu, MenuNote, StatusDot } from "../ui";

/** Listed first, in this order; the first two are also named on the button. */
const LEAD = ["US", "NSE", "CRYPTO", "FX"];
const SHORT: Record<string, string> = { CRYPTO: "Crypto", CME_ENERGY: "CME energy" };

const shortName = (session: MarketSession) => SHORT[session.market] ?? session.market;

/** "opens in 6h 12m" / "closes in 2h 40m": the verb states open or closed in words. */
function phase(session: MarketSession, now: number): string {
  if (session.open === null || session.open === undefined) return "hours unknown";
  // Its "close" is only where one daily bar ends and the next begins.
  if (session.market === "CRYPTO" && session.open) return "always open";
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

/** Which markets are open, as one button; its list says when each opens or closes. */
export function SessionRibbon() {
  const { data, isError } = useQuery(sessionsQuery);
  const now = useNow();
  if (isError) return <span className="text-data text-muted"><span className="hidden xl:inline">Market hours unavailable</span><span className="xl:hidden">No hours</span></span>;
  if (!data) return null;

  const lead = LEAD.flatMap((market) => data.filter((session) => session.market === market));
  const ordered = [...lead, ...data.filter((session) => !LEAD.includes(session.market))];
  const open = data.filter((session) => session.open).length;

  return (
    <Menu
      trigger={
        <button type="button" aria-label={`Market hours: ${open} of ${data.length} markets open`} className="inline-flex h-9 items-center gap-3 rounded-control px-2 text-data whitespace-nowrap hover:bg-raised data-[state=open]:bg-raised max-sm:gap-1 max-sm:px-1">
          {lead.slice(0, 2).map((session) => (
            <span key={session.market} className="hidden items-center gap-1.5 xl:inline-flex">
              <Dot session={session} />
              {shortName(session)}
            </span>
          ))}
          <span className="text-muted xl:hidden">{open} open</span>
          <Icon name="chevronDown" size={14} className="text-muted" />
        </button>
      }
    >
      <MenuNote>Market hours, your time</MenuNote>
      <ul aria-label="Market sessions" className="m-0 list-none p-0">
        {ordered.map((session) => (
          <li key={session.market} title={detail(session)} className="flex h-8 items-center gap-2.5 px-control-x whitespace-nowrap">
            <Dot session={session} />
            <span className="min-w-24 flex-1">{shortName(session)}</span>
            <span className="text-data text-muted">{phase(session, now)}</span>
          </li>
        ))}
      </ul>
      <IndexRows />
    </Menu>
  );
}
