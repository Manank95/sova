import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { manualQuery } from "../../api/manual";
import { MoneyText, Panel, Pct } from "../../ui";

/** The owner's own account beside the strategies, so hand trading can be compared with them.
 * Left out when it cannot be read: this page is about the strategies. */
export function ManualLine() {
  const { data } = useQuery(manualQuery);
  if (!data) return null;
  const count = data.holdings?.length ?? 0;
  return (
    <Panel
      title="Your manual account"
      hint={data.open ? "Traded by hand with its own money, so it is not in the figures above." : "Trade anything by hand with its own paper money, and compare it with the strategies."}
      actions={
        <Link to="/manual" className="text-ui text-accent hover:underline hover:underline-offset-4">
          {data.open ? "Open it" : "Set it up"}
        </Link>
      }
    >
      {data.open && data.value && data.gain && (
        <p className="m-0 flex flex-wrap items-baseline gap-x-6 gap-y-1 text-ui">
          <MoneyText value={data.value} digits={2} className="font-semibold" />
          <span className="flex gap-x-2">
            <MoneyText value={data.gain} signed digits={2} />
            <Pct value={data.gain_pct} signed />
          </span>
          <span className="text-muted">{count === 0 ? "nothing held" : `${count} ${count === 1 ? "holding" : "holdings"}`}</span>
        </p>
      )}
    </Panel>
  );
}
