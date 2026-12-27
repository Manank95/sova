import { useQuery } from "@tanstack/react-query";
import { getRouteApi, Link } from "@tanstack/react-router";
import { useMemo } from "react";
import { ApiError } from "../api/client";
import { explainError } from "../api/errors";
import { instrumentBarsQuery, instrumentQuery } from "../api/queries";
import type { BarInterval, BarsOut, InstrumentDetail } from "../api/types";
import { exchangeDay, formatPrice, formatQuantity, formatStamp, humanize } from "../lib/format";
import { useChainParam } from "../shell/audit/chainRef";
import { useMe } from "../shell/MeContext";
import { Badge, Disclosure, EmptyState, ErrorState, Icon, MoneyText, PageHeader, Panel, Segmented, Skeleton, SkeletonRows, StatTile, TileRow } from "../ui";
import { capital, useStrategyName } from "./portfolio/names";
import { TimeChart, type ChartSeries } from "../ui/lazy";

const route = getRouteApi("/instruments/$symbol");

const INTERVALS: readonly { value: BarInterval; label: string }[] = [
  { value: "1d", label: "Daily" },
  { value: "5m", label: "5 minutes" },
];
const RANGES: Record<BarInterval, readonly { value: string; label: string }[]> = {
  "1d": [
    { value: "1m", label: "1 month" },
    { value: "3m", label: "3 months" },
    { value: "6m", label: "6 months" },
    { value: "1y", label: "1 year" },
    { value: "all", label: "All" },
  ],
  "5m": [
    { value: "1d", label: "1 day" },
    { value: "5d", label: "5 days" },
    { value: "1m", label: "1 month" },
  ],
};
const DEFAULT_RANGE: Record<BarInterval, string> = { "1d": "3m", "5m": "5d" };

function seriesOf(data: BarsOut): ChartSeries[] {
  const daily = data.interval === "1d";
  const at = (iso: string) => (daily ? exchangeDay(iso, data.exchange_tz) : iso);
  return [
    {
      id: "price",
      kind: "candles",
      unit: "price",
      candles: data.bars.map((bar) => ({ t: at(bar.t), open: bar.open, high: bar.high, low: bar.low, close: bar.close })),
      markers: data.markers.map((marker) => ({ t: at(marker.t), side: marker.side === "sell" ? "sell" : "buy" })),
    },
  ];
}

function Price({ detail, interval, range, onInterval, onRange }: { detail: InstrumentDetail; interval: BarInterval; range: string; onInterval: (interval: BarInterval) => void; onRange: (range: string) => void }) {
  const chain = useChainParam();
  const nameOf = useStrategyName();
  const { data, error, isPending, refetch } = useQuery(instrumentBarsQuery(detail.symbol, detail.exchange, interval, range));
  const series = useMemo(() => (data ? seriesOf(data) : []), [data]);
  const markers = data?.markers ?? [];
  return (
    <Panel
      title="Price and our trades"
      meta={`${detail.currency}${interval === "1d" ? ", exchange days" : ", your time"}`}
      actions={
        <>
          <Segmented label="Bar interval" value={interval} onChange={onInterval} options={INTERVALS} />
          <Segmented label="Range" value={range} onChange={onRange} options={RANGES[interval]} />
        </>
      }
    >
      {isPending && (
        <div role="status">
          <span className="sr-only">Loading prices</span>
          <Skeleton className="h-[26rem] w-full" />
        </div>
      )}
      {error && <ErrorState compact explanation={explainError(error, "The price history")} onRetry={() => void refetch()} />}
      {data && data.bars.length === 0 && (
        <EmptyState compact title={`No ${interval === "1d" ? "daily" : "5-minute"} bars are stored for this range`}>
          {interval === "5m" ? "Intraday bars are kept only for instruments an intraday strategy trades. Switch to daily bars." : "Pick a longer range, or check the bars audit in data quality."}
        </EmptyState>
      )}
      {data && data.bars.length > 0 && (
        <>
          <TimeChart label={`${detail.symbol} ${interval === "1d" ? "daily" : "5-minute"} price in ${detail.currency}, ${data.bars.length} bars, ${markers.length} of our fills marked`} series={series} intraday={interval === "5m"} height={416} />
          <p className="m-0 mt-1 text-data text-muted">An arrow under a bar is one of our buys; an arrow above a bar is one of our sells.</p>
        </>
      )}
      {(data?.notes ?? []).map((note) => (
        <p key={note} className="m-0 mt-2 flex items-start gap-1.5 text-data text-muted">
          <Icon name="info" size={14} className="mt-px shrink-0 text-info" />
          {note}
        </p>
      ))}
      {markers.length > 0 && (
        <Disclosure summary={markers.length === 1 ? "Our fill in this range" : `Our ${markers.length} fills in this range`} className="mt-3">
          <ul className="m-0 flex list-none flex-col p-0 text-data">
            {markers.map((marker) => (
              <li key={marker.fill_id}>
                <button type="button" onClick={() => chain.open("fill", marker.fill_id)} title="Show what led to this fill" className="grid min-h-row w-full items-center gap-x-6 border-t border-line py-1.5 text-left hover:bg-raised sm:grid-cols-[12rem_14rem_minmax(0,1fr)]">
                  <span className="text-muted">{formatStamp(marker.t)}</span>
                  <span>
                    {marker.side === "sell" ? "Sold" : "Bought"}
                    {marker.quantity !== null && ` ${formatQuantity(marker.quantity)}`} at {formatPrice(marker.price, detail.currency)}
                  </span>
                  <span className="text-muted">{marker.strategy ? nameOf(marker.strategy) : "manual"}</span>
                </button>
              </li>
            ))}
          </ul>
        </Disclosure>
      )}
    </Panel>
  );
}

function Holdings({ detail }: { detail: InstrumentDetail }) {
  const nameOf = useStrategyName();
  return (
    <Panel title="Who holds it" meta={detail.holdings.length > 0 ? `${detail.holdings.length} ${detail.holdings.length === 1 ? "strategy" : "strategies"}` : undefined}>
      {detail.holdings.length === 0 ? (
        <EmptyState compact title="No strategy holds this now">
          Past fills, if any, are marked on the chart.
        </EmptyState>
      ) : (
        <ul className="m-0 list-none divide-y divide-line p-0">
          {detail.holdings.map((holding) => (
            <li key={holding.strategy ?? "manual"} className="flex flex-col gap-1.5 py-item text-data first:pt-0 last:pb-0">
              {holding.strategy ? (
                <Link to="/strategies/$key" params={{ key: holding.strategy }} search={{ tab: "positions" }} title={holding.strategy} className="text-ui font-semibold underline decoration-line underline-offset-4 hover:decoration-text">
                  {nameOf(holding.strategy)}
                </Link>
              ) : (
                <span className="text-ui font-semibold">Owner's manual bucket</span>
              )}
              <span className="flex flex-wrap justify-between gap-x-4">
                <span>
                  <MoneyText value={holding.value_base} /> <span className="text-muted">in {holding.quantity === null ? <MoneyText value={{ amount: null, currency: detail.currency }} /> : formatQuantity(holding.quantity)} units</span>
                </span>
                <MoneyText value={holding.unrealized_base} signed />
              </span>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}

/** One instrument: its price with our fills marked, who holds it, and the other listings when
 * the symbol exists on more than one exchange. */
export default function Instrument() {
  const me = useMe();
  const { symbol } = route.useParams();
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const allowed = me.sections.includes("positions");
  const { data, error, isPending, refetch } = useQuery({ ...instrumentQuery(symbol, search.exchange), enabled: allowed });
  const interval = search.interval ?? "1d";
  const range = RANGES[interval].some((option) => option.value === search.range) ? search.range! : DEFAULT_RANGE[interval];

  if (!allowed) {
    return (
      <EmptyState title="Instruments are not part of your access">
        The instrument view shows positions and fills, which the owner has not shared with this account.
      </EmptyState>
    );
  }
  if (isPending) {
    return (
      <div className="p-pad">
        <SkeletonRows rows={8} label={`Loading ${symbol}`} />
      </div>
    );
  }
  if (error instanceof ApiError && error.status === 404) {
    return (
      <EmptyState title={`No instrument called ${symbol}${search.exchange ? ` on ${search.exchange}` : ""} is known`}>
        Search for it by name with the search bar; symbols carry their exchange suffix, such as TECHM.NS.
      </EmptyState>
    );
  }
  if (error) return <ErrorState explanation={explainError(error, "This instrument")} onRetry={() => void refetch()} />;

  const alternatives = data.alternatives ?? [];
  const constraints = Object.entries(data.constraints);
  return (
    <div className="flex flex-col gap-gap p-pad">
      <PageHeader
        crumbs={[
          { label: "Portfolio", to: "/portfolio" },
          { label: "Positions", to: "/portfolio?tab=positions" },
        ]}
        title={data.symbol}
        lead={data.name}
        meta={
          <>
            <span>
              {data.exchange}, {data.market} market
            </span>
            <span>{data.asset_class.length <= 3 ? data.asset_class.toUpperCase() : capital(humanize(data.asset_class))}</span>
            <span>Priced in {data.currency}</span>
            {!data.is_active && <Badge>no longer active</Badge>}
          </>
        }
      />
      <TileRow label="Key figures">
        <StatTile label="Last close" sub={data.last_bar_at ? `on ${exchangeDay(data.last_bar_at, data.exchange_tz)}, exchange date` : undefined}>
          {data.last_close?.amount ? formatPrice(Number(data.last_close.amount), data.last_close.currency) : <span className="text-ui font-normal text-muted">no price stored</span>}
        </StatTile>
        <StatTile label="Held by" sub={data.holdings.length === 0 ? "past trades are marked on the chart" : "listed under the chart"}>{data.holdings.length === 0 ? "nobody" : data.holdings.length === 1 ? "1 strategy" : `${data.holdings.length} strategies`}</StatTile>
        {data.open_calls !== null && (
          <StatTile label="Open calls" sub="predictions waiting for their date">
            {data.open_calls}
          </StatTile>
        )}
      </TileRow>
      {alternatives.length > 0 && (
        <p className="m-0 flex flex-wrap items-center gap-x-4 gap-y-1 text-ui">
          <span className="text-muted">Also listed as</span>
          {alternatives.map((other) => (
            <Link key={other.id} to="/instruments/$symbol" params={{ symbol: other.symbol }} search={{ exchange: other.exchange }} className="underline decoration-line underline-offset-4 hover:decoration-text">
              {other.symbol} on {other.exchange}, {other.currency}
            </Link>
          ))}
        </p>
      )}
      <div className="flex flex-col gap-gap">
        <Price
          detail={data}
          interval={interval}
          range={range}
          onInterval={(next) => void navigate({ search: (previous) => ({ ...previous, interval: next, range: undefined }), replace: true })}
          onRange={(next) => void navigate({ search: (previous) => ({ ...previous, range: next }), replace: true })}
        />
        <div className={constraints.length > 0 ? "grid items-start gap-gap lg:grid-cols-2" : undefined}>
          <Holdings detail={data} />
          {constraints.length > 0 && (
            <Panel title="Trading rules">
              <dl className="m-0 flex flex-col gap-1.5 text-data">
                {constraints.map(([name, value]) => (
                  <div key={name} className="flex justify-between gap-4">
                    <dt className="text-muted">{capital(humanize(name))}</dt>
                    <dd className="m-0 min-w-0 text-right break-words">{typeof value === "object" ? JSON.stringify(value) : String(value)}</dd>
                  </div>
                ))}
              </dl>
            </Panel>
          )}
        </div>
      </div>
    </div>
  );
}
