import { Link } from "@tanstack/react-router";
import { lazy, Suspense } from "react";
import { useMe } from "../shell/MeContext";
import { destinationsFor } from "../shell/nav";
import { EmptyState, Panel, SkeletonRows } from "../ui";
import { Attention } from "./desk/Attention";
import { KpiStrip } from "./desk/KpiStrip";
import { NowRunning } from "./desk/NowRunning";
import { StrategyBoard } from "./desk/StrategyBoard";
import { Timeline } from "./desk/Timeline";

// The two intelligence panels sit at the foot of their columns and load after the first
// paint, so the board and the attention list are not held up by them (size budget, plan §3).
const ActiveThemes = lazy(() => import("./desk/ActiveThemes"));
const CallsMaturing = lazy(() => import("./desk/CallsMaturing"));

function Loading({ title }: { title: string }) {
  return (
    <Panel title={title}>
      <SkeletonRows rows={4} label={`Loading ${title.toLowerCase()}`} />
    </Panel>
  );
}

/**
 * The operating picture (plan §6.1): is anything wrong, what did the book do, what is waiting.
 * On a phone the order is summary, attention, strategies, today, themes, calls maturing.
 */
export default function Desk() {
  const me = useMe();
  if (!me.sections.includes("performance")) {
    const first = destinationsFor(me)[0];
    return (
      <EmptyState
        title="The Desk is not part of your access"
        action={first && <Link to={first.to} className="text-accent underline underline-offset-2">Go to {first.label}</Link>}
      >
        It shows fund performance, which the owner has not shared with this account.
      </EmptyState>
    );
  }
  return (
    <div className="flex flex-col gap-gap p-pad">
      <h1 className="sr-only">Desk</h1>
      <KpiStrip />
      <div className="flex flex-col gap-gap lg:grid lg:grid-cols-[minmax(0,1fr)_20rem] lg:items-start">
        <div className="contents lg:flex lg:min-w-0 lg:flex-col lg:gap-gap">
          <div className="order-2 min-w-0">
            <StrategyBoard />
          </div>
          {me.sections.includes("themes") && (
            <div className="order-5 min-w-0">
              <Suspense fallback={<Loading title="Active themes" />}>
                <ActiveThemes />
              </Suspense>
            </div>
          )}
        </div>
        <div className="contents lg:flex lg:min-w-0 lg:flex-col lg:gap-gap">
          <div className="order-1">
            <Attention />
          </div>
          {me.is_admin && (
            <div className="order-3">
              <NowRunning />
            </div>
          )}
          <div className="order-4">
            <Timeline />
          </div>
          {me.sections.includes("calls") && (
            <div className="order-6">
              <Suspense fallback={<Loading title="Calls maturing" />}>
                <CallsMaturing />
              </Suspense>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
