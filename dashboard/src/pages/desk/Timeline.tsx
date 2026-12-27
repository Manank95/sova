import { useQuery } from "@tanstack/react-query";
import { useState, type KeyboardEvent } from "react";
import { explainError } from "../../api/errors";
import { deskTimelineQuery } from "../../api/queries";
import type { ActivityItem, ActivityKind } from "../../api/types";
import { formatClock, formatStamp } from "../../lib/format";
import { chainRefOf, useChainParam } from "../../shell/audit/chainRef";
import { useMe } from "../../shell/MeContext";
import { EmptyState, ErrorState, InjectionFlag, Panel, Segmented, SkeletonRows, StatusDot, Untrusted, type DotShape, type Tone } from "../../ui";

const KIND: Partial<Record<ActivityKind, { word: string; tone: Tone; shape: DotShape }>> = {
  fill: { word: "fill", tone: "gain", shape: "on" },
  "order.placed": { word: "order", tone: "neutral", shape: "idle" },
  "decision.approved": { word: "approved", tone: "info", shape: "on" },
  "decision.rejected": { word: "rejected", tone: "fault", shape: "alert" },
  "prediction.registered": { word: "call", tone: "neutral", shape: "partial" },
  "prediction.scored": { word: "scored", tone: "info", shape: "partial" },
};

/** A scored call's title ends with its Brier score, which means nothing at a glance: it moves
 * to the tooltip. */
const BRIER = /, Brier ([\d.]+)$/;

/** A fill price carries every digit the simulator kept; two decimals say it from 1 up. */
const PRICE = /( at )([1-9]\d*\.\d{3,})/;

function Entry({ item }: { item: ActivityItem }) {
  const me = useMe();
  const chain = useChainParam();
  const kind = KIND[item.kind] ?? { word: item.kind, tone: "neutral" as const, shape: "idle" as const };
  const target = me.sections.includes("positions") ? chainRefOf(item.refs) : null;
  const brier = item.kind === "prediction.scored" ? BRIER.exec(item.title)?.[1] : undefined;
  const title = (brier ? item.title.replace(BRIER, "") : item.title).replace(PRICE, (_, at: string, price: string) => `${at}${Number(price).toFixed(2)}`);
  const flagId = `activity-flag-${item.id}`;
  const body = (
    <>
      <span className="relative z-10 flex h-5 items-center bg-surface group-hover:bg-raised">
        <StatusDot tone={kind.tone} shape={kind.shape} label={kind.word} />
      </span>
      {/* Plain text: a title can quote a fetched headline; a flagged one carries the flag. */}
      <span title={brier && `Brier score ${brier}, 0 is perfect`} className="line-clamp-2 text-ui [overflow-wrap:anywhere]">
        <Untrusted>{title}</Untrusted>
        {item.needs_human_review && (
          <>
            {" "}
            <InjectionFlag id={flagId} />
          </>
        )}
      </span>
      <time dateTime={item.at} title={formatStamp(item.at)} className="font-data text-data whitespace-nowrap text-muted">
        {formatClock(item.at)}
      </time>
      {item.detail && <span className="col-start-2 text-data text-muted [overflow-wrap:anywhere]">{item.detail}</span>}
    </>
  );
  const grid = "group grid w-full grid-cols-[auto_minmax(0,1fr)_auto] items-start gap-x-3 px-pad py-item text-left";
  return (
    // The line runs from this event's mark to the next one's: one thread down the day.
    <li className="relative after:absolute after:top-[calc(var(--sv-item)+20px)] after:-bottom-item after:left-[calc(var(--sv-pad)+4.5px)] after:w-px after:bg-line last:after:hidden">
      {target ? (
        <button type="button" onClick={() => chain.open(target.kind, target.id)} aria-label={`${title}. Show the audit chain`} aria-describedby={item.needs_human_review ? flagId : undefined} className={`${grid} hover:bg-raised`}>
          {body}
        </button>
      ) : (
        <div className={grid}>{body}</div>
      )}
    </li>
  );
}

/** Up and Down move between the events that open something. */
function onArrow(event: KeyboardEvent<HTMLOListElement>) {
  const step = event.key === "ArrowDown" ? 1 : event.key === "ArrowUp" ? -1 : 0;
  if (step === 0) return;
  const stops = [...event.currentTarget.querySelectorAll("button")];
  const next = stops[stops.indexOf(document.activeElement as HTMLButtonElement) + step];
  if (!next) return;
  event.preventDefault();
  next.focus();
}

type Show = "trades" | "calls" | "all";
const isCall = (item: ActivityItem) => item.kind.startsWith("prediction.");
const SHOWN = 4;

/** Decisions, orders, fills and calls of the last 24 hours, newest first, fed live. It opens
 * on the trades: the calls come in batches that would bury them. */
export function Timeline() {
  const { data, error, isPending, refetch } = useQuery(deskTimelineQuery);
  const [show, setShow] = useState<Show>("trades");
  const [whole, setWhole] = useState(false);
  const items = (data ?? []).filter((item) => show === "all" || isCall(item) === (show === "calls"));
  const rows = whole ? items : items.slice(0, SHOWN);
  return (
    <Panel
      title="Last 24 hours"
      actions={
        <Segmented
          label="Show"
          value={show}
          onChange={setShow}
          options={[
            { value: "trades", label: "Trades" },
            { value: "calls", label: "Calls" },
            { value: "all", label: "All" },
          ]}
        />
      }
      flush
      className="h-full"
    >
      {isPending && (
        <div className="p-pad">
          <SkeletonRows rows={5} label="Loading today's activity" />
        </div>
      )}
      {error && (
        <div className="p-pad">
          <ErrorState compact explanation={explainError(error, "Today's activity")} onRetry={() => void refetch()} />
        </div>
      )}
      {data && items.length === 0 && (
        <div className="p-pad">
          {data.length === 0 ? (
            <EmptyState compact title="No decisions, orders, fills or calls in the last 24 hours">
              They appear here as the worker makes them, without a reload.
            </EmptyState>
          ) : (
            <EmptyState compact title={show === "trades" ? "No trades in the last 24 hours" : "No calls in the last 24 hours"}>
              {show === "trades" ? "Choose Calls to see the forecasts made and checked." : "Choose Trades to see what was bought and sold."}
            </EmptyState>
          )}
        </div>
      )}
      {rows.length > 0 && (
        <ol aria-label="Last 24 hours" onKeyDown={onArrow} className="m-0 list-none p-0 py-1">
          {rows.map((item) => (
            <Entry key={item.id} item={item} />
          ))}
        </ol>
      )}
      {items.length > SHOWN && (
        <button type="button" aria-expanded={whole} onClick={() => setWhole((on) => !on)} className="flex min-h-row w-full items-center border-t border-line px-pad text-left text-data text-accent hover:bg-raised">
          {whole ? "Show fewer" : `Show all ${items.length}`}
        </button>
      )}
    </Panel>
  );
}
