import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { lazy, Suspense, type ReactNode } from "react";
import { deskSummaryQuery } from "../api/queries";
import { formatClock, formatStamp } from "../lib/format";
import { IndexStrip } from "../shell/IndexCloses";
import { useMe } from "../shell/MeContext";
import { destinationsFor } from "../shell/nav";
import { cx, EmptyState, PageHeader, Panel, SkeletonRows } from "../ui";
import { Attention } from "./desk/Attention";
import { Book } from "./desk/Book";
import { NowRunning } from "./desk/NowRunning";
import { StrategyBoard } from "./desk/StrategyBoard";
import { Timeline } from "./desk/Timeline";
import { Watchlist } from "./desk/Watchlist";

// The panels of the engine load after the first paint, so the book and the attention list are
// not held up by them.
const TopNews = lazy(() => import("./desk/TopNews"));
const ActiveThemes = lazy(() => import("./desk/ActiveThemes"));
const CallsMaturing = lazy(() => import("./desk/CallsMaturing"));

function Later({ title, children }: { title: string; children: ReactNode }) {
  return (
    <Suspense
      fallback={
        <Panel title={title} className="h-full">
          <SkeletonRows rows={5} label={`Loading ${title.toLowerCase()}`} />
        </Panel>
      }
    >
      {children}
    </Suspense>
  );
}

function AsOf() {
  const { data } = useQuery(deskSummaryQuery);
  if (!data) return null;
  return (
    <span title={formatStamp(data.as_of)}>
      {data.portfolio}, as of {formatClock(data.as_of)}
    </span>
  );
}

/**
 * The operating picture: what the book is worth, what matters in the news, what needs the
 * owner, then the strategies. The rows follow the width of the page itself,
 * which the docked chat narrows.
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
  const news = me.sections.includes("news");
  return (
    <div className="flex flex-col gap-gap p-pad">
      <PageHeader
        title="Desk"
        lead="How the paper book is doing, and what needs you."
        actions={
          <div className="flex flex-col items-end gap-1 text-data text-muted">
            <IndexStrip />
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
              {me.is_admin && <NowRunning />}
              <AsOf />
            </div>
          </div>
        }
      />
      <Book />
      <div className="grid gap-gap @min-[60rem]:grid-cols-12">
        <div className={cx("flex min-w-0 flex-col gap-gap", news ? "@min-[60rem]:order-last @min-[60rem]:col-span-4" : "@min-[60rem]:col-span-12")}>
          <Attention />
          <div className="flex-1">
            <Timeline />
          </div>
        </div>
        {news && (
          <div className="min-w-0 @min-[60rem]:col-span-8">
            <Later title="Top news">
              <TopNews />
            </Later>
          </div>
        )}
      </div>
      <StrategyBoard />
      <Watchlist />
      <div className="grid gap-gap @min-[60rem]:grid-flow-col @min-[60rem]:auto-cols-fr">
        {me.sections.includes("themes") && (
          <div className="min-w-0">
            <Later title="Active themes">
              <ActiveThemes />
            </Later>
          </div>
        )}
        {me.sections.includes("calls") && (
          <div className="min-w-0">
            <Later title="Calls due next">
              <CallsMaturing />
            </Later>
          </div>
        )}
      </div>
    </div>
  );
}
