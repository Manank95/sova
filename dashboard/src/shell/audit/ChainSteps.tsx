import { Link } from "@tanstack/react-router";
import { useState, type ReactNode } from "react";
import type { AuditChain, ChainSignal, DecisionRow, FillRow, LotRow, OrderRow, PredictionRow } from "../../api/types";
import { formatPct, formatPrice, formatQuantity, formatStamp, humanize } from "../../lib/format";
import { Disclosure, Icon, MoneyText, StatusDot, Untrusted } from "../../ui";
import { InjectionFlag } from "../../pages/news/marks";
import { outOf100 } from "../../pages/news/words";
import { RiskChecks } from "../../pages/shared/RiskChecks";

type Hop = "documents" | "claims" | "events" | "themes" | "predictions" | "signals" | "decisions" | "orders" | "fills" | "lots" | "positions";

/** The chain in causal order, top to bottom. */
const HOPS: readonly { hop: Hop; one: string; many: string }[] = [
  { hop: "documents", one: "Document", many: "Documents" },
  { hop: "claims", one: "Claim", many: "Claims" },
  { hop: "events", one: "Event", many: "Events" },
  { hop: "themes", one: "Theme", many: "Themes" },
  { hop: "predictions", one: "Call", many: "Calls" },
  { hop: "signals", one: "Signal", many: "Signals" },
  { hop: "decisions", one: "Decision", many: "Decisions" },
  { hop: "orders", one: "Order", many: "Orders" },
  { hop: "fills", one: "Fill", many: "Fills" },
  { hop: "lots", one: "Lot", many: "Lots" },
  { hop: "positions", one: "Position", many: "Positions" },
];

const LINK = "text-accent underline underline-offset-2";

function Facts({ children }: { children: ReactNode }) {
  return <p className="m-0 font-data text-data text-muted">{children}</p>;
}

function StrategyLink({ strategy }: { strategy: string | null }) {
  if (!strategy) return <>owner's manual bucket</>;
  return (
    <Link to="/strategies/$key" params={{ key: strategy }} search={{}} className={LINK}>
      {strategy}
    </Link>
  );
}

function SymbolLink({ symbol, exchange }: { symbol: string; exchange?: string }) {
  return (
    <Link to="/instruments/$symbol" params={{ symbol }} search={{ exchange }} className={LINK}>
      {symbol}
    </Link>
  );
}

function price(value: { amount: string | null; currency: string } | null | undefined): string {
  return value?.amount ? formatPrice(Number(value.amount), value.currency) : "no price";
}

const qty = (value: string | null) => (value === null ? "quantity hidden" : `${formatQuantity(value)} units`);

function Skill({ chain, id }: { chain: AuditChain; id: string | null | undefined }) {
  const skill = (chain.skill_versions ?? []).find((version) => version.id === id);
  if (!skill) return null;
  return (
    <Facts>
      Skill {skill.skill}, version {skill.version} ({skill.status})
    </Facts>
  );
}

function Prediction({ row, chain }: { row: PredictionRow; chain: AuditChain }) {
  return (
    <>
      <p className="m-0 text-ui">
        {row.symbol ? <SymbolLink symbol={row.symbol} /> : (row.market ?? "market")} {row.direction} at {formatPct(row.confidence * 100, 0)} by {row.agent ?? "an agent"}
      </p>
      {/* Model-written: text only. */}
      {row.claim && <p className="m-0 text-ui break-words text-muted">{row.claim}</p>}
      <Facts>
        {row.status}
        {row.hit !== null && row.hit !== undefined && (row.hit ? ", came true" : ", did not come true")}
        {typeof row.brier === "number" && `, error score ${row.brier.toFixed(3)} (Brier, lower is better)`}. Made {formatStamp(row.registered_at)}, due {formatStamp(row.horizon_end)}
      </Facts>
      <Skill chain={chain} id={row.skill_version_id} />
    </>
  );
}

function Signal({ row, chain }: { row: ChainSignal; chain: AuditChain }) {
  return (
    <>
      <p className="m-0 text-ui">
        <span className="uppercase">{row.action}</span> <SymbolLink symbol={row.symbol} /> from <StrategyLink strategy={row.strategy} />
      </p>
      {row.rationale && <p className="m-0 text-ui break-words text-muted">{row.rationale}</p>}
      <Facts>
        {typeof row.strength === "number" && `strength ${outOf100(row.strength)} out of 100, `}
        {row.horizon && `horizon ${row.horizon}, `}
        {formatStamp(row.created_at)}
      </Facts>
      <Skill chain={chain} id={row.skill_version_id} />
    </>
  );
}

function Decision({ row }: { row: DecisionRow }) {
  const rejected = row.status === "rejected";
  return (
    <>
      <p className="m-0 flex flex-wrap items-center gap-x-1.5 text-ui">
        {rejected && <StatusDot tone="fault" shape="alert" label="rejected" />}
        <span className="uppercase">{row.action}</span> <SymbolLink symbol={row.symbol} exchange={row.exchange} /> {row.status} by {humanize(row.decided_by)}
      </p>
      {row.reason && <p className="m-0 text-ui break-words text-muted">{row.reason}</p>}
      {row.recorded_reason && row.recorded_reason !== row.reason && (
        <Disclosure summary="As the strategy recorded it">
          <p className="m-0 font-data text-data break-words text-muted">{row.recorded_reason}</p>
        </Disclosure>
      )}
      <Facts>
        <StrategyLink strategy={row.strategy} />, {qty(row.quantity)}, notional <MoneyText value={row.notional} />, {formatStamp(row.created_at)}
      </Facts>
      <RiskChecks checks={row.risk_checks} />
    </>
  );
}

function Order({ row }: { row: OrderRow }) {
  return (
    <>
      <p className="m-0 text-ui">
        <span className="uppercase">{row.side}</span> <SymbolLink symbol={row.symbol} exchange={row.exchange} /> {row.order_type}, {row.status}
      </p>
      <Facts>
        {qty(row.quantity)}
        {row.filled_quantity !== null && `, ${formatQuantity(row.filled_quantity)} filled`}
        {row.limit_price && `, limit ${price(row.limit_price)}`}
        {row.avg_fill_price && `, average fill ${price(row.avg_fill_price)}`}
      </Facts>
      <Facts>
        {row.mode} order at the {row.broker} broker, placed {formatStamp(row.placed_at)}
      </Facts>
    </>
  );
}

function Fill({ row }: { row: FillRow }) {
  return (
    <>
      <p className="m-0 text-ui">
        <span className="uppercase">{row.side}</span> <SymbolLink symbol={row.symbol} exchange={row.exchange} /> at {price(row.price)}
      </p>
      <Facts>
        {qty(row.quantity)}, notional <MoneyText value={row.notional} />, fee <MoneyText value={row.fee} />, {formatStamp(row.filled_at)}
      </Facts>
    </>
  );
}

function Lot({ row }: { row: LotRow }) {
  return (
    <>
      <p className="m-0 text-ui">
        <SymbolLink symbol={row.symbol} exchange={row.exchange} /> lot, {row.status}, cost {price(row.cost_basis)} a unit
      </p>
      <Facts>
        {qty(row.quantity)}
        {row.quantity_remaining !== null && `, ${formatQuantity(row.quantity_remaining)} still held`}, opened {formatStamp(row.opened_at)}
        {row.closed_at && `, closed ${formatStamp(row.closed_at)}`}
      </Facts>
      {row.realized_pnl && (
        <Facts>
          Realised <MoneyText value={row.realized_pnl} signed />
          {row.wash_sale_flag && ", flagged as a wash sale"}
        </Facts>
      )}
    </>
  );
}

/** Ids of the claims and documents that belong to an event triage flagged: their text is the
 * same suspect text, one hop earlier, so they carry the same marker. */
function flaggedSources(chain: AuditChain): { claims: Set<string>; documents: Set<string> } {
  const events = new Set((chain.events ?? []).filter((event) => event.needs_human_review).map((event) => event.id));
  const claims = (chain.claims ?? []).filter((claim) => events.has(claim.event_id));
  const documents = new Set(claims.flatMap((claim) => (claim.document_id ? [claim.document_id] : [])));
  // A chain with one event, flagged: every document in it is that event's.
  if (events.size > 0 && (chain.events ?? []).length === 1) for (const document of chain.documents ?? []) documents.add(document.id);
  return { claims: new Set(claims.map((claim) => claim.id)), documents };
}

const Flag = () => (
  <p className="m-0">
    <InjectionFlag />
  </p>
);

function blocks(chain: AuditChain, hop: Hop): { id: string; body: ReactNode }[] {
  const flagged = flaggedSources(chain);
  switch (hop) {
    case "documents":
      return (chain.documents ?? []).map((row) => ({
        id: row.id,
        body: (
          <>
            {/* Fetched text and address: shown as text, never as markup or a live link. */}
            <p className="m-0 text-ui break-words">{row.title || "Untitled document"}</p>
            {flagged.documents.has(row.id) && <Flag />}
            <Facts>
              {row.source ?? "unknown source"}
              {row.published_at && `, published ${formatStamp(row.published_at)}`}
            </Facts>
            {row.url && <p className="m-0 font-data [overflow-wrap:anywhere] text-data text-muted">{row.url}</p>}
          </>
        ),
      }));
    case "claims":
      return (chain.claims ?? []).map((row) => ({
        id: row.id,
        body: (
          <>
            <p className="m-0 text-ui break-words">{row.text}</p>
            {flagged.claims.has(row.id) && <Flag />}
            {typeof row.confidence === "number" && <Facts>{formatPct(row.confidence * 100, 0)} sure of it</Facts>}
          </>
        ),
      }));
    case "events":
      return (chain.events ?? []).map((row) => ({
        id: row.id,
        body: (
          <>
            <p className="m-0 text-ui break-words">{row.title}</p>
            {row.needs_human_review && <Flag />}
            <Facts>
              {humanize(row.event_type)}
              {row.occurred_at && `, ${formatStamp(row.occurred_at)}`}
              {typeof row.importance === "number" && `, importance ${outOf100(row.importance)} out of 100`}
            </Facts>
          </>
        ),
      }));
    case "themes":
      return (chain.themes ?? []).map((row) => ({
        id: row.id,
        body: (
          <>
            {/* Model-written title: text only. */}
            <p className="m-0 text-ui break-words">
              <Link to="/themes/$id" params={{ id: row.id }} search={{}} className={LINK}>
                <Untrusted>{row.title}</Untrusted>
              </Link>
            </p>
            <Facts>
              {row.stage ? `${humanize(row.stage)}, ` : ""}
              {row.status}, reached through {row.via.length > 0 ? row.via.map((via) => (via === "prediction" ? "the call" : `the ${via}`)).join(" and ") : "the chain"}
            </Facts>
          </>
        ),
      }));
    case "predictions":
      return (chain.predictions ?? []).map((row) => ({ id: row.id, body: <Prediction row={row} chain={chain} /> }));
    case "signals":
      return (chain.signals ?? []).map((row) => ({ id: row.id, body: <Signal row={row} chain={chain} /> }));
    case "decisions":
      return (chain.decisions ?? []).map((row) => ({ id: row.id, body: <Decision row={row} /> }));
    case "orders":
      return (chain.orders ?? []).map((row) => ({ id: row.id, body: <Order row={row} /> }));
    case "fills":
      return (chain.fills ?? []).map((row) => ({ id: row.id, body: <Fill row={row} /> }));
    case "lots":
      return (chain.lots ?? []).map((row) => ({ id: row.id, body: <Lot row={row} /> }));
    case "positions":
      return (chain.positions ?? []).map((row) => ({
        id: row.id,
        body: (
          <>
            <p className="m-0 text-ui">
              <SymbolLink symbol={row.symbol} exchange={row.exchange} /> held by <StrategyLink strategy={row.strategy} />
            </p>
            <Facts>
              {qty(row.quantity)}, average cost {price(row.avg_cost)}
            </Facts>
          </>
        ),
      }));
  }
}

/** Shown per hop before "Show all": a busy event can carry dozens of documents and claims,
 * and the row asked about should not be pushed off the screen by them. */
const PER_HOP = 3;

interface StepRow {
  id: string;
  body: ReactNode;
}

function Rows({ rows, startId, many, detail }: { rows: StepRow[]; startId: string; many: string; detail?: ReactNode }) {
  const [all, setAll] = useState(false);
  // The row the drawer was opened on is always among those shown.
  const first = rows.slice(0, PER_HOP);
  const start = rows.find((row) => row.id === startId);
  const shown = all ? rows : start && !first.includes(start) ? [...first.slice(0, PER_HOP - 1), start] : first;
  return (
    <div className="mt-1.5 flex flex-col gap-3">
      {shown.map((row) => {
        const isStart = row.id === startId;
        return (
          <div key={row.id} className={`flex min-w-0 flex-col gap-1 ${isStart ? "rounded-panel border border-line bg-raised p-3" : ""}`}>
            {isStart && <span className="text-data text-muted">Opened from this row</span>}
            {row.body}
            {isStart && detail}
          </div>
        );
      })}
      {rows.length > PER_HOP && (
        <button type="button" aria-expanded={all} onClick={() => setAll((open) => !open)} className="self-start text-data text-accent underline underline-offset-2">
          {all ? `Show fewer ${many.toLowerCase()}` : `Show all ${rows.length} ${many.toLowerCase()}`}
        </button>
      )}
    </div>
  );
}

/**
 * The chain as connected steps, top to bottom. A hop with no rows is left out; a hop the
 * viewer's access does not cover is named as such. The row the drawer was opened on is marked,
 * and `detail` (a call's rationale, an event's triage) is shown inside it.
 */
export function ChainSteps({ chain, detail }: { chain: AuditChain; detail?: ReactNode }) {
  // `withheld` entries are sentences that name the hops ("themes (section 'themes')"). A hop
  // is marked as not part of the access only when it is named and has no row to show.
  const withheld = chain.withheld ?? [];
  // The part in brackets names the section, not a hop ("... and lots (section 'positions')").
  const named = (hop: Hop) => withheld.some((entry) => new RegExp(`\\b${hop}\\b`).test(entry.replace(/\(.*\)/, "")));
  const steps = HOPS.map((entry) => {
    const rows = blocks(chain, entry.hop);
    return { ...entry, rows, hidden: rows.length === 0 && named(entry.hop) };
  }).filter((step) => step.rows.length > 0 || step.hidden);
  if (steps.length === 0) return <p className="m-0 text-ui text-muted">Nothing is linked to this row yet.</p>;
  return (
    <ol className="m-0 list-none p-0">
      {steps.map((step, index) => (
        <li key={step.hop} data-hop={step.hop} className="relative pb-6 pl-6 last:pb-0">
          {index < steps.length - 1 && <span aria-hidden="true" className="absolute top-3 bottom-0 left-[5px] w-px bg-line" />}
          <span aria-hidden="true" className={`absolute top-1 left-0 size-[11px] rounded-full border-2 bg-surface ${step.hidden ? "border-line" : "border-muted"}`} />
          <h3 className="m-0 text-ui font-semibold">{step.rows.length > 1 ? `${step.many}, ${step.rows.length}` : step.rows.length === 1 ? step.one : step.many}</h3>
          {step.hidden ? (
            <p className="m-0 flex items-center gap-1.5 text-ui text-muted">
              <Icon name="lock" size={14} className="shrink-0" />
              Not part of your access.
            </p>
          ) : (
            <Rows rows={step.rows} startId={chain.start.id} many={step.many} detail={detail} />
          )}
        </li>
      ))}
    </ol>
  );
}
