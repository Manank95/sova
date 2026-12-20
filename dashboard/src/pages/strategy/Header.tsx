import type { ReactNode } from "react";
import type { StrategyDetail, StrategyEvidence } from "../../api/types";
import { formatDate, formatPct, formatRelative, formatStamp, humanize } from "../../lib/format";
import { useNow } from "../../lib/useNow";
import { AskButton } from "../../shell/chat/ChatUi";
import { canControl, useStrategyAction } from "../../shell/controls";
import { useMe } from "../../shell/MeContext";
import { AllocationBar, Badge, Button, MoneyText, Pct, StatusDot } from "../../ui";
import { statusLook } from "../strategies/strategyStatus";

const plural = (count: number, one: string, many: string) => `${count} ${count === 1 ? one : many}`;

/** The plain "evidence so far" line, built only from what the server counted. */
function evidenceLine(evidence: StrategyEvidence): string {
  const parts: string[] = [];
  if (evidence.paper_trades !== null) {
    parts.push(
      evidence.paper_trades === 0
        ? "No paper trades yet"
        : `${plural(evidence.paper_trades, "paper trade", "paper trades")}${evidence.first_trade_at ? ` since ${formatDate(evidence.first_trade_at)}` : ""}`,
    );
  }
  if (evidence.closed_lots !== null) parts.push(`${plural(evidence.closed_lots, "lot", "lots")} closed`);
  if (evidence.scored_calls !== null) {
    let calls = `${plural(evidence.scored_calls, "call", "calls")} scored`;
    if (evidence.hit_rate !== null) calls += `, ${formatPct(evidence.hit_rate * 100, 0)} came true`;
    if (evidence.brier !== null) calls += `, Brier ${evidence.brier.toFixed(3)}`;
    parts.push(calls);
  }
  if (evidence.open_calls !== null) parts.push(`${plural(evidence.open_calls, "call", "calls")} open`);
  parts.push(evidence.backtests === 0 ? "no backtest on record" : plural(evidence.backtests, "backtest", "backtests"));
  return `${parts.join("; ")}.`;
}

function Figure({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex flex-col">
      <dt className="text-data text-muted">{label}</dt>
      <dd className="m-0 font-data text-ui whitespace-nowrap">{children}</dd>
    </div>
  );
}

function Controls({ detail }: { detail: StrategyDetail }) {
  const me = useMe();
  const act = useStrategyAction();
  const controls = detail.controls;
  if (!controls || !canControl(me)) return null;
  return (
    <div className="flex flex-col items-start gap-1 sm:items-end">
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
      {controls.resume_blocked && <p className="m-0 max-w-80 text-data text-muted sm:text-right">Resume is not offered: {controls.resume_blocked}</p>}
    </div>
  );
}

function NextRun({ at }: { at: string }) {
  const now = useNow();
  return <time dateTime={at} title={formatStamp(at)}>{formatRelative(at, now)}</time>;
}

/** Who the strategy is, where its capital stands, what it has earned, and the owner's controls. */
export function Header({ detail }: { detail: StrategyDetail }) {
  const look = statusLook(detail.status);
  const allocation = detail.allocation;
  const flags = detail.flags ?? [];
  const pnl = detail.pnl;
  return (
    <header className="flex flex-col gap-gap rounded-panel border border-line bg-surface p-pad">
      <div className="flex flex-wrap items-start gap-x-6 gap-y-2">
        <div className="min-w-0 flex-1 basis-80">
          <h1 className="m-0 flex flex-wrap items-center gap-x-2 gap-y-1 text-title font-semibold">
            {detail.key}
            {flags.map((flag) => (
              <Badge key={flag} tone="signal">
                {humanize(flag)}
              </Badge>
            ))}
          </h1>
          <p className="m-0 text-ui text-muted">{detail.name}</p>
          <p className="m-0 mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-ui">
            <span className="inline-flex items-center gap-1.5">
              <StatusDot tone={look.tone} shape={look.shape} label={look.label} />
              {look.label}
            </span>
            <span className="text-muted">{detail.markets.join(", ")}</span>
            <span className="text-muted">{humanize(detail.family)} family{detail.is_custom ? ", custom" : ""}</span>
            {detail.next_run && (
              <span className="text-muted">
                next run <NextRun at={detail.next_run} />
              </span>
            )}
          </p>
        </div>
        <div className="flex flex-col items-start gap-1 sm:items-end">
          <Controls detail={detail} />
          <AskButton refs={[{ kind: "strategy", id: detail.key }]} />
        </div>
      </div>

      <div className="grid gap-x-8 gap-y-3 lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
        <section aria-label="Allocation" className="flex min-w-0 flex-col gap-1.5">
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
              <dl className="m-0 flex flex-wrap gap-x-6 gap-y-1">
                <Figure label="Target">{formatPct(allocation.target_pct, 1)}</Figure>
                <Figure label="Bounds">
                  {allocation.min_pct === null ? "none" : formatPct(allocation.min_pct, 0)} to {allocation.max_pct === null ? "none" : formatPct(allocation.max_pct, 0)}
                </Figure>
                <Figure label="Effective">{formatPct(allocation.effective_pct, 1)}</Figure>
                <Figure label="Bucket">
                  <MoneyText value={allocation.bucket} />
                </Figure>
                <Figure label="In use">
                  <MoneyText value={allocation.used} /> <span className="text-muted">{typeof allocation.used_of_bucket_pct === "number" && `${formatPct(allocation.used_of_bucket_pct, 0)} of bucket`}</span>
                </Figure>
              </dl>
              {allocation.virtual && <p className="m-0 text-data text-muted">Not trading, so this allocation is on paper only and deploys nothing.</p>}
            </>
          ) : (
            <p className="m-0 text-ui text-muted">No allocation yet. The first one is created with <code>sova paper init</code>.</p>
          )}
        </section>
        <section aria-label="Profit and loss" className="min-w-0">
          <dl className="m-0 flex flex-wrap gap-x-6 gap-y-1">
            <Figure label="Total P&L">
              <MoneyText value={pnl.total} signed /> <Pct value={pnl.return_on_bucket_pct} signed />
            </Figure>
            <Figure label="Realised">
              <MoneyText value={pnl.realized} signed />
            </Figure>
            <Figure label="Unrealised">
              <MoneyText value={pnl.unrealized} signed />
            </Figure>
            <Figure label="Buy fees">
              <MoneyText value={pnl.fees} digits={2} />
            </Figure>
            {detail.day_pnl && (
              <Figure label="Today">
                <MoneyText value={detail.day_pnl} signed />
              </Figure>
            )}
            {detail.positions_open !== null && (
              <Figure label="Positions">
                {detail.positions_open}
                {(detail.pending_orders ?? 0) > 0 && <span className="text-muted"> +{detail.pending_orders} pending</span>}
              </Figure>
            )}
          </dl>
          <p className="m-0 mt-2 text-data text-muted">Evidence so far: {evidenceLine(detail.evidence)}</p>
        </section>
      </div>
    </header>
  );
}
