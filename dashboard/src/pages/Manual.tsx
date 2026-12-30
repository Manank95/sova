import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { useEffect, useMemo, useRef, useState } from "react";
import { explainError } from "../api/errors";
import { manualQuery, manualTradesQuery, manualValuesQuery } from "../api/manual";
import type { ManualAccount, MutationResult } from "../api/types";
import { formatClock, formatDate, formatPrice } from "../lib/format";
import { canControl } from "../shell/controls";
import { useMe } from "../shell/MeContext";
import { EmptyState, ErrorState, MoneyText, PageHeader, Panel, Pct, Skeleton, StatTile, TileRow } from "../ui";
import { TimeChart, type ChartSeries } from "../ui/lazy";
import { Holdings, Trades, Waiting } from "./manual/lists";
import { OpenAccount } from "./manual/OpenAccount";
import { Ticket, type Picked } from "./manual/Ticket";
import { useAttempt } from "./manual/useAttempt";
import { lotWords } from "./manual/words";

const route = getRouteApi("/manual");

function Figures({ data }: { data: ManualAccount }) {
  const { value, gain, day, free_cash: free, realized, started_with: started } = data;
  if (!value || !gain || !free || !realized || !started) return null;
  const kept = data.cash?.amount !== free.amount;
  return (
    <TileRow label="Your manual account">
      <StatTile label="Account value" sub={<>started with <MoneyText value={started} />{data.opened_at && ` on ${formatDate(data.opened_at)}`}</>}>
        <MoneyText value={value} digits={2} roll />
      </StatTile>
      <StatTile label="Gain since the start" sub={<><Pct value={data.gain_pct} signed />, <MoneyText value={realized} signed digits={2} /> of it from sales and fees</>}>
        <MoneyText value={gain} signed digits={2} />
      </StatTile>
      <StatTile label="Last session" sub="what your holdings made">
        {day ? <MoneyText value={day} signed digits={2} /> : <span className="text-muted">—</span>}
      </StatTile>
      <StatTile label="Free cash" sub={kept ? "after what waiting orders need" : "ready to trade"}>
        <MoneyText value={free} digits={2} />
      </StatTile>
    </TileRow>
  );
}

/** Drawn from the second stored day on: one total a day, never a price. */
function ValueChart() {
  const { data } = useQuery(manualValuesQuery);
  const series = useMemo<ChartSeries[] | null>(() => {
    const points = (data ?? []).flatMap((point) => (point.value.amount === null ? [] : [{ t: point.at, value: Number(point.value.amount) }]));
    if (new Set(points.map((point) => point.t.slice(0, 10))).size < 2) return null;
    return [{ id: "value", kind: "line", tone: "accent", unit: "price", points }];
  }, [data]);
  if (!series) return null;
  return (
    <Panel title="Account value" meta="one figure a day, after the US close">
      <TimeChart label="The value of your manual account, day by day" series={series} height={240} />
    </Panel>
  );
}

/** What the server did with an order, in a sentence. */
function outcomeOf(result: MutationResult): string {
  const after = result.after ?? {};
  const lot = lotWords(String(after.quantity), String(after.symbol));
  if (after.status !== "filled") return `Your order to ${after.side} ${lot} is waiting.`;
  return `${after.side === "buy" ? "Bought" : "Sold"} ${lot} at ${formatPrice(Number(after.price), String(after.currency))}.`;
}

/** Waiting orders are filled by the worker, away from this page: when the account's holdings
 * or orders change, the list of trades is read again. */
function useTradesFollow(data: ManualAccount | undefined): void {
  const client = useQueryClient();
  const now = data ? JSON.stringify([data.holdings?.map((row) => [row.symbol, row.quantity]), data.waiting?.map((row) => row.id)]) : null;
  const seen = useRef<string | null>(null);
  useEffect(() => {
    if (now !== null && seen.current !== null && seen.current !== now) void client.invalidateQueries({ queryKey: manualTradesQuery.queryKey });
    if (now !== null) seen.current = now;
  }, [client, now]);
}

/** The owner's own paper account, traded by hand at live prices. */
export default function Manual() {
  const me = useMe();
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const allowed = canControl(me);
  const ticket = useRef<HTMLDivElement>(null);
  const [picked, setPicked] = useState<Picked>({ times: 0, side: "buy", focus: false });
  const [outcome, setOutcome] = useState<string | null>(null);
  const attempt = useAttempt({
    onDone: (result) => {
      setOutcome(outcomeOf(result));
      setPicked((previous) => ({ times: previous.times + 1, side: result.after?.side === "sell" ? "sell" : "buy", focus: false }));
    },
  });
  const { data, error, isPending, refetch } = useQuery({ ...manualQuery, enabled: allowed });
  useTradesFollow(data);
  if (!allowed) {
    return <EmptyState title="The manual account is the owner's own">It is not part of the fund and is not shared.</EmptyState>;
  }
  // `resetScroll: false`: the router would otherwise put the page back where it was.
  const show = (symbol: string) => void navigate({ search: (previous) => ({ ...previous, symbol: symbol || undefined }), replace: true, resetScroll: false });
  const type = (symbol: string) => {
    setOutcome(null);
    setPicked((previous) => ({ ...previous, side: "buy", focus: false })); // a typed ticker starts as a buy
    show(symbol);
  };
  const pick = (symbol: string) => {
    if (attempt.locked || attempt.state === "working") return; // the open order comes first
    setOutcome(null);
    setPicked((previous) => ({ times: previous.times + 1, side: "sell", focus: true }));
    show(symbol);
    const box = ticket.current?.getBoundingClientRect();
    if (box && (box.top < 0 || box.bottom > window.innerHeight)) ticket.current?.scrollIntoView({ block: "start" });
  };
  const live = data?.holdings?.some((row) => row.price_source === "live" && row.market_open);
  return (
    <div className="flex flex-col gap-gap p-pad">
      <PageHeader
        title="Manual"
        lead="Your own paper account: buy and sell anything by hand, at live prices."
        actions={data?.open && <span className="text-data text-muted">{error ? `Not updating since ${formatClock(data.as_of)}` : live ? `Live, updated ${formatClock(data.as_of)}` : `Updated ${formatClock(data.as_of)}`}</span>}
      />
      {isPending && (
        <div role="status" className="flex flex-col gap-gap">
          <span className="sr-only">Loading your manual account</span>
          <Skeleton className="h-28 w-full" />
          <Skeleton className="h-96 w-full" />
        </div>
      )}
      {error && !data && <ErrorState explanation={explainError(error, "The manual account")} onRetry={() => void refetch()} />}
      {data && !data.open && <OpenAccount suggested={data.default_amount} />}
      {data?.open && (
        <>
          <Figures data={data} />
          <div className="grid items-start gap-gap @min-[60rem]:grid-cols-12">
            <div ref={ticket} className="min-w-0 scroll-mt-4 @min-[60rem]:order-last @min-[60rem]:col-span-4">
              <Ticket symbol={search.symbol ?? ""} picked={picked} onSymbol={type} attempt={attempt} outcome={outcome} />
            </div>
            <div className="flex min-w-0 flex-col gap-gap @min-[60rem]:col-span-8">
              <Holdings rows={data.holdings ?? []} notes={data.notes ?? []} onPick={pick} />
              <Waiting rows={data.waiting ?? []} />
              <ValueChart />
              <Trades />
            </div>
          </div>
        </>
      )}
    </div>
  );
}
