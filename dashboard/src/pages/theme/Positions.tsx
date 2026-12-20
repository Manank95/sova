import { Link } from "@tanstack/react-router";
import type { ThemePosition } from "../../api/types";
import { MoneyText } from "../../ui";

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
        <li key={`${position.symbol}:${position.strategy ?? ""}:${position.pending}`} className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 py-1.5 first:pt-0 last:pb-0">
          <Link to="/instruments/$symbol" params={{ symbol: position.symbol }} search={{}} className="text-ui font-semibold underline decoration-line underline-offset-2 hover:decoration-text">
            {position.symbol}
          </Link>
          <span className="font-data text-data">
            <MoneyText value={position.exposure} />
            {position.pending && <span className="text-muted">, buy not filled yet</span>}
          </span>
          <span className="basis-full font-data text-data text-muted">
            {position.strategy ? (
              <Link to="/strategies/$key" params={{ key: position.strategy }} search={{}} className="underline underline-offset-2">
                {position.strategy}
              </Link>
            ) : (
              "owner's manual bucket"
            )}
            , {LINK_WORDS[position.link] ?? position.link}
          </span>
        </li>
      ))}
    </ul>
  );
}
