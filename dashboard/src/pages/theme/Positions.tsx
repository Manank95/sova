import { Link } from "@tanstack/react-router";
import type { ThemePosition } from "../../api/types";
import { humanize } from "../../lib/format";
import { MoneyText } from "../../ui";

const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

const LINK_WORDS: Record<string, string> = {
  affected: "holds an affected instrument",
  call: "opened for one of the theme's calls",
  "affected+call": "opened for a call, and an affected instrument",
};

/** Positions of the caller's book tied to the theme, and how each is tied. */
export function Positions({ positions }: { positions: readonly ThemePosition[] }) {
  if (positions.length === 0) return <p className="m-0 text-ui text-muted">Nothing in the book is tied to this theme.</p>;
  return (
    <ul aria-label="Positions tied to this theme" className="m-0 flex list-none flex-col divide-y divide-line p-0">
      {positions.map((position) => (
        <li key={`${position.symbol}:${position.strategy ?? ""}:${position.pending}`} className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 py-item first:pt-0 last:pb-0">
          <Link to="/instruments/$symbol" params={{ symbol: position.symbol }} search={{}} className="text-ui font-semibold hover:underline hover:underline-offset-4">
            {position.symbol}
          </Link>
          <span className="font-data text-data">
            <MoneyText value={position.exposure} />
            {position.pending && <span className="text-muted">, buy not filled yet</span>}
          </span>
          <span className="basis-full font-data text-data text-muted">
            {position.strategy ? (
              <Link to="/strategies/$key" params={{ key: position.strategy }} search={{}} className="hover:underline hover:underline-offset-4">
                {capital(humanize(position.strategy))}
              </Link>
            ) : (
              "Bought by hand"
            )}
            , {LINK_WORDS[position.link] ?? position.link}
          </span>
        </li>
      ))}
    </ul>
  );
}
