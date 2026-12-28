import type { ReactNode } from "react";
import type { StrategyDetail, StrategyEvidence } from "../../api/types";
import { formatDate, formatPct, formatRelative, formatStamp, humanize } from "../../lib/format";
import { useNow } from "../../lib/useNow";
import { AskButton } from "../../shell/chat/ChatUi";
import { canControl, useStrategyAction } from "../../shell/controls";
import { useMe } from "../../shell/MeContext";
import { Accuracy, accuracyOf, accuracyWords, AllocationBar, AllocationMeter, Badge, Button, countOf, Disclosure, FEW, MoneyText, PageHeader, Pct, StatTile, StatusDot, Term, TileRow, type GlossaryKey } from "../../ui";
import { strategyMethod, strategyTitle } from "../strategies/strategyName";
import { statusLook } from "../strategies/strategyStatus";

const plural = (count: number, one: string, many: string) => `${count} ${count === 1 ? one : many}`;

/** The plain "evidence so far" line, built only from what the server counted. */
function evidenceLine(evidence: StrategyEvidence): string {
  const parts: string[] = [];
  if (evidence.paper_trades !== null) {
    parts.push(
      evidence.paper_trades === 0
        ? "no paper trades yet"
        : `${plural(evidence.paper_trades, "paper trade", "paper trades")}${evidence.first_trade_at ? ` since ${formatDate(evidence.first_trade_at)}` : ""}`,
    );
  }
  if (evidence.closed_lots !== null) parts.push(`${plural(evidence.closed_lots, "position", "positions")} closed`);
  if (evidence.scored_calls !== null) {
    let calls = evidence.hit_rate === null ? `${plural(evidence.scored_calls, "call", "calls")} checked` : `${countOf(evidence.hit_rate, evidence.scored_calls)} calls came true`;
    if (evidence.brier !== null && evidence.scored_calls >= FEW) calls += `, ${accuracyWords(accuracyOf(evidence.brier))}`;
    parts.push(calls);
  }
  if (evidence.open_calls !== null) parts.push(`${plural(evidence.open_calls, "call", "calls")} open`);
  parts.push(evidence.backtests === 0 ? "no backtest on record" : plural(evidence.backtests, "backtest", "backtests"));
  return `${parts.join("; ")}.`;
}

function Figure({ label, term, children }: { label: string; term?: GlossaryKey; children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col">
      <dt className="flex h-5 items-center text-data text-muted">{term ? <Term id={term}>{label}</Term> : label}</dt>
      <dd className="m-0 mt-0.5 font-data text-ui">{children}</dd>
    </div>
  );
}

function Controls({ detail }: { detail: StrategyDetail }) {
  const me = useMe();
  const act = useStrategyAction();
  const controls = detail.controls;
  if (!controls || !canControl(me)) return null;
  return (
    <>
      <div role="group" aria-label="Owner controls" className="flex flex-wrap gap-2">
        {controls.can_pause && (
          <Button icon="pause" onClick={() => act({ kind: "pause", key: detail.key })}>
            Pause
          </Button>
        )}
        {controls.can_resume && (
          <Button icon="play" onClick={() => act({ kind: "resume", key: detail.key })}>
            Resume
          </Button>
        )}
        {controls.can_flatten && (
          <Button variant="danger" onClick={() => act({ kind: "flatten", key: detail.key })}>
            Flatten
          </Button>
        )}
        {detail.allocation && !detail.allocation.locked && <Button onClick={() => act({ kind: "target", key: detail.key })}>Set target</Button>}
      </div>
      {controls.resume_blocked && <p className="order-last m-0 basis-full text-data text-muted sm:text-right">Resume is not offered: {controls.resume_blocked}</p>}
    </>
  );
}

function NextRun({ at }: { at: string }) {
  const now = useNow();
  return <time dateTime={at} title={formatStamp(at)}>{formatRelative(at, now)}</time>;
}

function Tiles({ detail }: { detail: StrategyDetail }) {
  const { allocation, evidence, pnl } = detail;
  const name = strategyTitle(detail.name, detail.key);
  return (
    <TileRow label="Key figures">
      <StatTile
        label="Total result"
        sub={
          <>
            <Pct value={pnl.return_on_bucket_pct} signed /> on its money
            {detail.positions_open === 0 && (evidence.closed_lots ?? 0) > 0 && `, all from ${plural(evidence.closed_lots!, "closed trade", "closed trades")}`}
            {detail.day_pnl && (
              <>
                , today <MoneyText value={detail.day_pnl} signed />
              </>
            )}
          </>
        }
      >
        <span className="text-title sm:text-figure">
          <MoneyText value={pnl.total} signed />
        </span>
      </StatTile>
      <StatTile
        label="Invested"
        term="used"
        sub={
          allocation && (
            <AllocationMeter
              target={allocation.effective_pct}
              used={allocation.used_pct}
              detail={`${allocation.used_pct === null ? "The share in use is not available" : `${formatPct(allocation.used_pct, 1)} of the book is invested`}. It may use ${formatPct(allocation.effective_pct, 1)}.`}
            />
          )
        }
      >
        {allocation ? <span className="text-title sm:text-figure"><MoneyText value={allocation.used} /></span> : <span className="text-muted">nothing</span>}
      </StatTile>
      {detail.positions_open !== null && (
        <StatTile label="Open positions" sub={detail.pending_orders === null ? undefined : `${detail.pending_orders} orders waiting`}>
          {detail.positions_open}
        </StatTile>
      )}
      {evidence.paper_trades !== null && (
        <StatTile label="Paper trades" sub={evidence.first_trade_at ? `since ${formatDate(evidence.first_trade_at)}` : "none so far"}>
          {evidence.paper_trades}
        </StatTile>
      )}
      {evidence.brier !== null && (
        <StatTile label="Its calls" term="accuracy" sub={evidence.hit_rate === null ? undefined : `${countOf(evidence.hit_rate, evidence.scored_calls ?? 0)} came true`}>
          <span className="block text-ui font-normal tracking-normal">
            <Accuracy brier={evidence.brier} scored={evidence.scored_calls ?? 0} subject={name} />
          </span>
        </StatTile>
      )}
    </TileRow>
  );
}

/** The allocation with its limits, the parts of the result, and what the record rests on. */
function Money({ detail }: { detail: StrategyDetail }) {
  const { allocation, pnl } = detail;
  return (
    <Disclosure boxed summary="Limits, fees and track record">
      <div className="flex flex-col gap-4">
        <div className="grid gap-x-10 gap-y-5 @min-[60rem]:grid-cols-2">
          <section aria-label="Allocation" className="flex min-w-0 flex-col gap-3">
            {allocation ? (
              <>
                <AllocationBar
                  target={allocation.target_pct}
                  min={allocation.min_pct}
                  max={allocation.max_pct}
                  effective={allocation.effective_pct}
                  used={allocation.used_pct}
                  scaleMax={Math.max(10, (allocation.max_pct ?? allocation.target_pct) * 1.1, allocation.effective_pct * 1.1)}
                  label={`Target ${allocation.target_pct}% of equity, bounds ${allocation.min_pct ?? "none"} to ${allocation.max_pct ?? "none"}, effective ${allocation.effective_pct.toFixed(1)}%, ${allocation.used_pct === null ? "share in use not available" : `${allocation.used_pct}% in use`}`}
                />
                <dl className="m-0 grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-4">
                  <Figure label="Target" term="target">{formatPct(allocation.target_pct, 1)}</Figure>
                  <Figure label="Adjusted" term="effective">{formatPct(allocation.effective_pct, 1)}</Figure>
                  <Figure label="Limits">
                    {allocation.min_pct === null ? "none" : formatPct(allocation.min_pct, 0)} to {allocation.max_pct === null ? "none" : formatPct(allocation.max_pct, 0)}
                  </Figure>
                  <Figure label="Its money">
                    <MoneyText value={allocation.bucket} />
                    {typeof allocation.used_of_bucket_pct === "number" && <span className="block text-data text-muted">{formatPct(allocation.used_of_bucket_pct, 0)} used</span>}
                  </Figure>
                </dl>
                {allocation.virtual && <p className="m-0 text-data text-muted">Not trading, so this allocation is on paper only and deploys nothing.</p>}
              </>
            ) : (
              <p className="m-0 text-ui text-muted">
                No allocation yet. The first one is created with <code>sova paper init</code>.
              </p>
            )}
          </section>
          <section aria-label="Profit and loss" className="min-w-0">
            <dl className="m-0 grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-3">
              <Figure label="From closed positions">
                <MoneyText value={pnl.realized} signed />
              </Figure>
              <Figure label="From open positions">
                <MoneyText value={pnl.unrealized} signed />
              </Figure>
              <Figure label="Buy fees">
                <MoneyText value={pnl.fees} digits={2} />
              </Figure>
            </dl>
          </section>
        </div>
        <p className="m-0 text-data text-muted">Evidence so far: {evidenceLine(detail.evidence)}</p>
      </div>
    </Disclosure>
  );
}

/** Who the strategy is, the owner's controls, its key figures, and the rest behind a line. */
export function Header({ detail }: { detail: StrategyDetail }) {
  const look = statusLook(detail.status);
  return (
    <>
      <PageHeader
        crumbs={[{ label: "Strategies", to: "/strategies" }]}
        title={strategyTitle(detail.name, detail.key)}
        lead={strategyMethod(detail.name) || undefined}
        meta={
          <>
            <span className="inline-flex items-center gap-1.5 text-text">
              <StatusDot tone={look.tone} shape={look.shape} label={look.label} />
              <span aria-hidden="true">{look.label}</span>
            </span>
            {(detail.flags ?? []).map((flag) => (
              <Badge key={flag} tone="signal">
                {humanize(flag)}
              </Badge>
            ))}
            <span>{detail.key}</span>
            <span>{detail.markets.join(", ")}</span>
            <span>{humanize(detail.family)} family</span>
            {detail.is_custom && <span>custom</span>}
            <span title={detail.next_run ? undefined : "No scheduled job runs this strategy"}>{detail.next_run ? <>next run <NextRun at={detail.next_run} /></> : "not scheduled"}</span>
          </>
        }
        actions={
          // On a phone the actions ask for the whole row, so they go below the title.
          <div className="flex flex-wrap items-center gap-2">
            <AskButton refs={[{ kind: "strategy", id: detail.key }]} />
            <Controls detail={detail} />
          </div>
        }
      />
      <Tiles detail={detail} />
      <Money detail={detail} />
    </>
  );
}
