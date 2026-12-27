import { useQuery } from "@tanstack/react-query";
import { indexesQuery } from "../api/queries";
import type { MarketIndex } from "../api/types";
import { MenuNote, MenuSeparator, Pct } from "../ui";

const level = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
const dayText = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", timeZone: "UTC" });
const dayOf = (row: MarketIndex) => dayText.format(new Date(`${row.session}T00:00:00Z`));
const words = (row: MarketIndex) => `${row.name}: closed at ${row.close.toLocaleString("en-US")} on ${dayOf(row)}, change against the session before`;

/** The exchanges' last closes on the Desk's title line. Stored daily closes, so the date is
 * always said; on a page too narrow for it the market hours menu has the same figures. */
export function IndexStrip() {
  const { data } = useQuery(indexesQuery);
  if (!data || data.length === 0) return null;
  const same = data.every((row) => row.session === data[0]!.session);
  return (
    <div className="hidden items-baseline gap-x-5 font-data text-data whitespace-nowrap @min-[62rem]:flex">
    <dl aria-label="Index closes" className="m-0 flex items-baseline gap-x-5 text-text">
      {data.map((row) => (
        <div key={row.symbol} title={words(row)} className="flex items-baseline gap-1.5">
          <dt className="text-muted">
            {row.name}
            {!same && `, ${dayOf(row)}`}
          </dt>
          <dd className="m-0">
            {level.format(row.close)} <Pct value={row.change_pct} signed />
          </dd>
        </div>
      ))}
    </dl>
      {same && <span>close {dayOf(data[0]!)}</span>}
    </div>
  );
}

/** The same closes inside the market hours menu, on every page and width. */
export function IndexRows() {
  const { data } = useQuery(indexesQuery);
  if (!data || data.length === 0) return null;
  return (
    <>
      <MenuSeparator />
      <MenuNote>Last closes</MenuNote>
      <ul aria-label="Index closes" className="m-0 list-none p-0">
        {data.map((row) => (
          <li key={row.symbol} title={words(row)} className="grid h-8 grid-cols-[minmax(5rem,1fr)_auto_5rem_3.5rem] items-center gap-2.5 px-control-x text-data whitespace-nowrap">
            <span className="text-ui">{row.name}</span>
            <span className="font-data">{level.format(row.close)}</span>
            <span className="text-right font-data">
              <Pct value={row.change_pct} signed />
            </span>
            <span className="text-right text-muted">{dayOf(row)}</span>
          </li>
        ))}
      </ul>
    </>
  );
}
