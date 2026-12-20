import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { flattenStrategy, pauseStrategy, resumeStrategy, setTarget } from "../api/mutate";
import { strategyDetailQuery } from "../api/queries";
import type { MutationResult, StrategyAllocation } from "../api/types";
import { formatPct } from "../lib/format";
import { ConfirmDialog, TextField } from "../ui";
import { useControl, type StrategyAction, type StrategyActionKind } from "./controls";

type StatusKind = Exclude<StrategyActionKind, "target">;

/** Queued orders of the strategy, as the screen knew them. Null: not known to this viewer. */
interface Queue {
  buys: number | null;
  sells: number | null;
}

const count = (value: unknown): number => (typeof value === "number" ? value : Array.isArray(value) ? value.length : 0);
const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

const buysCancelled = (buys: number | null) =>
  buys === null ? "Cancels the strategy's queued buys." : buys === 0 ? "There are no queued buys to cancel." : `Cancels ${plural(buys, "queued buy", "queued buys")}.`;

/** What the action will do, in the order it happens, with the counts the screen holds. */
function body(kind: StatusKind, key: string, queue: Queue): string {
  if (kind === "pause") {
    const sells = queue.sells === null ? "Queued sells still fill at the next open." : queue.sells === 0 ? "No sells are queued." : `${plural(queue.sells, "queued sell", "queued sells")} still ${queue.sells === 1 ? "fills" : "fill"} at the next open.`;
    return `${buysCancelled(queue.buys)} ${sells} Open positions stay until you flatten. The engine skips ${key} on its next runs; Resume returns it to paper trading.`;
  }
  if (kind === "resume") return `${key} goes back to paper trading and decides again on its next scheduled run. This only undoes a pause; it never promotes a strategy.`;
  return `${buysCancelled(queue.buys)} Then a close is sent through the engine for every open paper position of ${key}: markets that are open fill now, the rest are queued for their next open. ${key} keeps its status and may open new positions on its next run unless it is paused. While a flatten is still queued, a second one is refused as already flattening.`;
}

const LABEL: Record<StatusKind, { verb: string; button: string; done: string; danger: boolean }> = {
  pause: { verb: "Pause", button: "Pause strategy", done: "Paused", danger: false },
  resume: { verb: "Resume", button: "Resume strategy", done: "Resumed", danger: false },
  flatten: { verb: "Flatten", button: "Flatten strategy", done: "Flattened", danger: true },
};

/** What the server reports it did, from the counts in `after`. */
function summary(kind: StatusKind, key: string, result: MutationResult): string {
  const after = result.after ?? {};
  const problems: string[] = [];
  if (count(after.buys_left) > 0) problems.push(`${plural(count(after.buys_left), "buy", "buys")} could not be cancelled`);
  let parts: string[];
  if (kind === "pause") {
    parts = [`${plural(count(after.buys_cancelled), "queued buy", "queued buys")} cancelled`];
    if (count(after.sells_queued) > 0) parts.push(`${plural(count(after.sells_queued), "queued sell", "queued sells")} still to fill`);
  } else if (kind === "flatten") {
    parts = [`${plural(count(after.positions), "position", "positions")} closing`];
    if (count(after.closed) > 0) parts.push(`${count(after.closed)} closed now`);
    if (count(after.queued) > 0) parts.push(`${count(after.queued)} queued for the next open`);
    if (count(after.already_closing) > 0) parts.push(`${count(after.already_closing)} already closing`);
    parts.push(`${plural(count(after.buys_cancelled), "queued buy", "queued buys")} cancelled`);
    if (count(after.refused) > 0) problems.push(`${plural(count(after.refused), "close was", "closes were")} refused by the risk layer`);
    if (count(after.unfilled) > 0) problems.push(`${plural(count(after.unfilled), "close", "closes")} did not fill`);
  } else {
    return `${LABEL[kind].done} ${key}`;
  }
  return `${LABEL[kind].done} ${key}: ${parts.join(", ")}${problems.length > 0 ? `; ${problems.join("; ")}` : ""}`;
}

function StatusDialog({ action, onClose }: { action: { kind: StatusKind; key: string }; onClose: () => void }) {
  const control = useControl();
  const { data } = useQuery(strategyDetailQuery(action.key));
  const label = LABEL[action.kind];
  const request = { pause: pauseStrategy, resume: resumeStrategy, flatten: flattenStrategy }[action.kind];
  const live: Queue | null = data ? { buys: data.controls?.pending_buys ?? null, sells: data.controls?.pending_sells ?? null } : null;
  // The counts the dialog first showed; the text does not move under the reader. If the queue
  // changes meanwhile a note says so (the action applies to what is queued when it runs).
  const [opened, setOpened] = useState<Queue | null>(null);
  if (live && !opened) setOpened(live);
  const queue = opened ?? { buys: null, sells: null };
  const moved = opened !== null && live !== null && action.kind !== "resume" && (live.buys !== opened.buys || live.sells !== opened.sells);
  return (
    <ConfirmDialog
      open
      onOpenChange={(open) => !open && onClose()}
      title={`${label.verb} ${action.key}`}
      description={body(action.kind, action.key, queue)}
      confirmLabel={label.button}
      danger={label.danger}
      onConfirm={(reason, attemptKey) => control(request(action.key, reason), attemptKey, (result) => summary(action.kind, action.key, result))}
    >
      {moved && live && (
        <p role="status" className="m-0 text-ui">
          The queue has moved since this opened: now {live.buys ?? "an unknown number of"} queued buys and {live.sells ?? "an unknown number of"} queued sells. The action applies to whatever is queued when it runs.
        </p>
      )}
    </ConfirmDialog>
  );
}

function TargetDialog({ strategy, onClose }: { strategy: string; onClose: () => void }) {
  const control = useControl();
  const { data } = useQuery(strategyDetailQuery(strategy));
  const [value, setValue] = useState("");
  const live = data?.allocation ?? null;
  // The allocation the dialog first showed. The band and "now" stay on it; if the live one
  // moves (a refetch, someone else's change) the dialog says so instead of quietly following.
  const [opened, setOpened] = useState<StrategyAllocation | null>(null);
  if (live && !opened) setOpened(live);
  const allocation = opened;
  const target = Number(value);
  const lo = allocation?.min_pct ?? 0;
  const hi = allocation?.max_pct ?? 100;
  const ready = allocation !== null && value.trim() !== "" && Number.isFinite(target) && target >= lo && target <= hi && target !== allocation.target_pct;
  const moved = allocation !== null && live !== null && (live.target_pct !== allocation.target_pct || live.min_pct !== allocation.min_pct || live.max_pct !== allocation.max_pct);
  return (
    <ConfirmDialog
      open
      onOpenChange={(open) => !open && onClose()}
      title={`Set the target of ${strategy}`}
      description={
        allocation
          ? `The owner target is ${formatPct(allocation.target_pct, 1)} of equity. The new target must stay inside the stored bounds, ${formatPct(lo, 1)} to ${formatPct(hi, 1)}, and is in force at once: the next run sizes against it. The allocator's tilt on this strategy is dropped until its next review. The bounds themselves do not change.`
          : data
            ? `${strategy} has no allocation yet, so there is no target to change. The first one is created with sova paper init.`
            : "Loading the current allocation."
      }
      confirmLabel="Set target"
      ready={ready}
      stale={moved && live && `Now: target ${formatPct(live.target_pct, 1)}, bounds ${formatPct(live.min_pct ?? 0, 1)} to ${formatPct(live.max_pct ?? 100, 1)}.`}
      onConfirm={(reason, attemptKey) => control(setTarget(strategy, { target_pct: target, reason }), attemptKey, `Set the target of ${strategy} to ${formatPct(target, 1)}`)}
    >
      {allocation && (
        <TextField label="New target, percent of equity" type="number" min={lo} max={hi} value={value} onChange={setValue} help={`Between ${lo} and ${hi}. Now ${allocation.target_pct}.`} />
      )}
    </ConfirmDialog>
  );
}

/** The confirm dialog for one owner action. Its own chunk: fetched when an action is first opened. */
export default function ControlDialog({ action, onClose }: { action: StrategyAction; onClose: () => void }) {
  if (action.kind === "target") return <TargetDialog key={action.key} strategy={action.key} onClose={onClose} />;
  return <StatusDialog key={`${action.kind}:${action.key}`} action={{ kind: action.kind, key: action.key }} onClose={onClose} />;
}
