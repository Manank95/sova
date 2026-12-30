import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { ApiError } from "../../api/client";
import { explainError } from "../../api/errors";
import { manualQuoteQuery, placeManualOrder } from "../../api/manual";
import type { ManualOrderBody, ManualQuote } from "../../api/types";
import { formatAmount, formatClock, formatDayClock, formatPrice, formatStamp } from "../../lib/format";
import { useDebounced } from "../../shell/search";
import { Button, ErrorState, Icon, Panel, Pct, Segmented, SelectField, Skeleton, TextField, Untrusted } from "../../ui";
import type { Attempt } from "./useAttempt";
import { formatUnits, read, type Kind, type Side, type Unit } from "./words";

const SIDES = [
  { value: "buy", label: "Buy" },
  { value: "sell", label: "Sell" },
] as const;
const KINDS = [
  { value: "market", label: "At the live price" },
  { value: "limit", label: "At my price or better (limit)" },
  { value: "stop", label: "Once the price passes a level (stop)" },
];

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-3">
      <dt className="text-muted">{label}</dt>
      <dd className="m-0 text-right font-data">{children}</dd>
    </div>
  );
}

function Note({ icon, tone, role, children }: { icon: "warn" | "fault" | "lock"; tone: string; role: "status" | "alert"; children: ReactNode }) {
  return (
    <p role={role} className="m-0 flex items-start gap-1.5 text-ui">
      <Icon name={icon} className={`mt-0.5 shrink-0 ${tone}`} />
      <span>{children}</span>
    </p>
  );
}

function Price({ quote, stuck }: { quote: ManualQuote; stuck: boolean }) {
  const when = quote.market_open && !quote.stale ? `Live, traded at ${formatClock(quote.price_at)}` : `${quote.market_open ? "Last trade" : "Market closed. Last price"}, ${formatDayClock(quote.price_at)}`;
  return (
    <div className="flex flex-col gap-0.5">
      <p className="m-0 flex flex-wrap items-baseline gap-x-2.5">
        <span className="font-data text-title font-semibold">{formatPrice(Number(quote.price.amount), quote.currency)}</span>
        <Pct value={quote.change_pct} signed />
      </p>
      <p className="m-0 text-data text-muted">
        {quote.name ? <Untrusted>{quote.name}</Untrusted> : quote.symbol}
        {quote.exchange && quote.asset_class !== "crypto" && `, ${quote.exchange}`}
      </p>
      <p className="m-0 text-data text-muted" title={`${formatStamp(quote.price_at)}, from ${quote.source}`}>
        {stuck ? `Not updating. Last read: ${formatDayClock(quote.price_at)}` : when}
      </p>
    </div>
  );
}

interface FormProps {
  quote: ManualQuote;
  start: Side;
  /** Put the cursor in the size field: the form was opened from a holding. */
  focus: boolean;
  attempt: Attempt;
}

function OrderForm({ quote, start, focus, attempt }: FormProps) {
  const form = useRef<HTMLFormElement>(null);
  const [side, setSide] = useState<Side>(start);
  const [kind, setKind] = useState<Kind>("market");
  const [unit, setUnit] = useState<Unit>("shares");
  const [size, setSize] = useState("");
  const [level, setLevel] = useState("");
  const [note, setNote] = useState("");
  const { state, failure, locked } = attempt;
  useEffect(() => {
    if (focus) form.current?.querySelector<HTMLInputElement>("input")?.focus({ preventScroll: true });
  }, [focus]);
  // The fields lock with the attempt; the keyboard goes to the one thing left to press.
  useEffect(() => {
    if (locked) form.current?.querySelector<HTMLButtonElement>("button[type=submit]")?.focus({ preventScroll: true });
  }, [locked]);
  const { order, problem, note: fate } = read(quote, { side, kind, unit, size, level });
  const base = quote.free_cash.currency;
  const coin = quote.asset_class === "crypto";
  const shares = coin ? "Units" : "Shares";
  const free = Number(quote.free_cash.amount ?? Infinity);
  const submit = () => {
    if (locked) return void attempt.retry();
    if (!order || problem) return;
    const body: ManualOrderBody = { symbol: quote.symbol, side, order_type: kind, note };
    if (unit === "shares") body.quantity = size.trim();
    else body.amount = size.trim();
    if (kind === "limit") body.limit_price = level.trim();
    if (kind === "stop") body.stop_price = level.trim();
    if (kind === "market" && quote.market_open) body.shown_price = quote.price.amount ?? undefined;
    void attempt.send(placeManualOrder(body));
  };
  return (
    <form
      ref={form}
      className="flex flex-col gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <fieldset disabled={locked} className="m-0 flex min-w-0 flex-col gap-3 border-0 p-0">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Segmented label="Buy or sell" value={side} onChange={setSide} options={SIDES} />
          <Segmented
            label="Size in"
            value={unit}
            onChange={(next) => {
              setUnit(next);
              setSize(""); // 10 shares are not 10 dollars
            }}
            options={[
              { value: "shares", label: shares },
              { value: "money", label: base },
            ]}
          />
        </div>
        <TextField
          label={unit === "shares" ? shares : `Amount, ${base}`}
          type="number"
          min={0}
          step={unit === "money" ? 100 : coin ? 0.01 : 1}
          value={size}
          onChange={setSize}
          help={side === "buy" ? `You have ${formatAmount(free, base, 2)} free.` : `You have ${formatUnits(quote.sellable)} to sell.`}
        />
        {side === "sell" && Number(quote.sellable) > 0 && (
          <Button
            variant="ghost"
            className="self-start"
            onClick={() => {
              setUnit("shares");
              setSize(quote.sellable);
            }}
          >
            Sell all of it
          </Button>
        )}
        <SelectField label="When" value={kind} onChange={(next) => setKind(next as Kind)} options={KINDS} />
        {kind !== "market" && (
          <TextField
            label={`${kind === "limit" ? "Limit" : "Stop"} price, ${quote.currency}`}
            type="number"
            min={0}
            value={level}
            onChange={setLevel}
            help={
              kind === "limit"
                ? `Trades at ${side === "buy" ? "this price or lower" : "this price or higher"}. Checked once a minute while the market is open.`
                : `Trades at the live price once it has ${side === "sell" ? "fallen" : "risen"} to this. Checked once a minute while the market is open.`
            }
          />
        )}
        <TextField label="Note to yourself (optional)" value={note} onChange={(text) => setNote(text.slice(0, 300))} />
      </fieldset>
      {!locked && order && !problem && (
        <dl className="m-0 flex flex-col gap-1 border-t border-line pt-3 text-data">
          {unit === "money" && <Row label={shares}>{formatUnits(order.quantity)}</Row>}
          <Row label="Fee">{formatAmount(order.fee, quote.currency, 2)}</Row>
          <Row label={side === "buy" ? "Cost, about" : "You get, about"}>{formatAmount(order.total, base, 2)}</Row>
        </dl>
      )}
      {!locked && problem && (
        <Note icon="warn" tone="text-signal" role="status">
          {problem}
        </Note>
      )}
      {failure && (
        <Note icon="fault" tone="text-fault" role="alert">
          {failure}
        </Note>
      )}
      {!locked && !problem && fate && <p className="m-0 text-data text-muted">{fate}</p>}
      <div className="flex gap-2">
        <Button type="submit" variant="primary" className="min-w-0 flex-1" disabled={!locked && (!order || problem !== null)} state={state}>
          {locked ? "Try again" : `${side === "buy" ? "Buy" : "Sell"} ${order ? `${formatUnits(order.quantity)} ` : ""}${quote.symbol}`}
        </Button>
        {locked && <Button onClick={attempt.reset}>Start over</Button>}
      </div>
    </form>
  );
}

export interface Picked {
  /** Goes up each time a holding is opened or an order is done, so the form starts afresh. */
  times: number;
  side: Side;
  /** Opened from a holding: the cursor goes to the size. */
  focus: boolean;
}

interface TicketProps {
  symbol: string;
  picked: Picked;
  onSymbol: (symbol: string) => void;
  attempt: Attempt;
  /** What the last order did, in a sentence. */
  outcome: string | null;
}

/** The order ticket: a ticker, its live price, and one order. The attempt is the page's, so an
 * order without an answer is not forgotten when the form changes. */
export function Ticket({ symbol, picked, onSymbol, attempt, outcome }: TicketProps) {
  const done = useRef<HTMLParagraphElement>(null);
  const [typed, setTyped] = useState(symbol);
  const [last, setLast] = useState(symbol);
  if (symbol !== last) {
    setLast(symbol);
    if (symbol !== typed.trim().toUpperCase()) setTyped(symbol);
  }
  useEffect(() => {
    if (outcome) done.current?.focus({ preventScroll: true });
  }, [outcome, picked.times]);
  const wanted = useDebounced(typed.trim().toUpperCase(), 500);
  const asked = typed.trim() === "" ? "" : wanted;
  const { data, error, isFetching, refetch } = useQuery(manualQuoteQuery(asked));
  const quote = data && data.symbol === asked ? data : null;
  const unknown = error instanceof ApiError && (error.status === 404 || error.status === 422);
  const held = attempt.locked || attempt.state === "working";
  return (
    <Panel title="Trade" hint="Paper money, live prices.">
      <div className="flex flex-col gap-gap">
        <fieldset disabled={held} className="m-0 min-w-0 border-0 p-0">
          <TextField
            label="Ticker"
            type="search"
            value={typed}
            placeholder="AAPL"
            onChange={(text) => {
              setTyped(text);
              onSymbol(text.trim().toUpperCase());
            }}
            help="US and Indian stocks and funds, and crypto: AAPL, RELIANCE.NS, BTC-USD."
          />
        </fieldset>
        {outcome && (
          <p ref={done} role="status" tabIndex={-1} className="m-0 flex items-start gap-1.5 text-ui outline-none">
            <Icon name="check" className="mt-0.5 shrink-0 text-gain" />
            <span>{outcome}</span>
          </p>
        )}
        {asked !== "" && !quote && isFetching && !error && (
          <div role="status">
            <span className="sr-only">Loading the price of {asked}</span>
            <Skeleton className="h-16 w-full" />
          </div>
        )}
        {error && unknown && !quote && <p role="status" className="m-0 text-ui">No price was found for {asked}. Check the ticker; Indian ones end in .NS or .BO, crypto in -USD.</p>}
        {error && !unknown && !quote && <ErrorState compact explanation={explainError(error, "The live price")} onRetry={() => void refetch()} />}
        {quote && (
          <>
            <Price quote={quote} stuck={error !== null} />
            {quote.tradable || held ? (
              <OrderForm key={`${quote.symbol}:${picked.times}`} quote={quote} start={picked.side} focus={picked.focus} attempt={attempt} />
            ) : (
              <Note icon="lock" tone="text-muted" role="status">
                It cannot be traded here: {quote.reason}.
              </Note>
            )}
          </>
        )}
      </div>
    </Panel>
  );
}
