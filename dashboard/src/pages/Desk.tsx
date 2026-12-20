import { Link } from "@tanstack/react-router";
import { useMe } from "../shell/MeContext";
import { destinationsFor } from "../shell/nav";
import { EmptyState } from "../ui";
import { Attention } from "./desk/Attention";
import { KpiStrip } from "./desk/KpiStrip";
import { NowRunning } from "./desk/NowRunning";
import { StrategyBoard } from "./desk/StrategyBoard";
import { Timeline } from "./desk/Timeline";

/**
 * The operating picture (plan §6.1): is anything wrong, what did the book do, what is waiting.
 * On a phone the order is summary, attention, strategies, today.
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
      <div className="flex flex-col gap-gap lg:grid lg:grid-cols-[minmax(0,1fr)_20rem] lg:items-start xl:grid-cols-[minmax(0,1fr)_22rem]">
        <div className="order-2 min-w-0 lg:order-none">
          <StrategyBoard />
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
        </div>
      </div>
    </div>
  );
}
