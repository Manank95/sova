import { useQuery } from "@tanstack/react-query";
import { Link, useRouterState } from "@tanstack/react-router";
import type { FeedStatus } from "../api/activityFeed";
import { deskAttentionQuery, opsHealthQuery } from "../api/queries";
import { formatSpan } from "../lib/format";
import { Badge, cx, Icon, IconButton, StatusDot, Tooltip } from "../ui";
import { AppearanceMenu } from "./AppearanceMenu";
import { useChatUi } from "./chat/ChatUi";
import { useMe } from "./MeContext";
import { useOpenNotes, useOpenProposals, useStagedSkillVersions } from "./proposals/useOpenProposals";
import { SessionRibbon } from "./SessionRibbon";
import { UserMenu } from "./UserMenu";

const usd = new Intl.NumberFormat(undefined, { style: "currency", currency: "USD", maximumFractionDigits: 2 });

const MOD_K = /Mac|iPhone|iPad/.test(navigator.platform) ? "⌘K" : "Ctrl K";

const FEED: Record<FeedStatus, string> = {
  live: "Screens update live from the activity stream.",
  polling: "The activity stream is down; checking for changes every 15 seconds.",
  connecting: "Connecting to the activity stream.",
};

/** Worker heartbeat and today's model spend against the daily budget. Admin only (ops). */
function WorkerStatus({ feed }: { feed: FeedStatus }) {
  const { data, isError } = useQuery(opsHealthQuery);
  if (isError) {
    return (
      <Tooltip content="Worker health did not load. Run sova doctor in a terminal to see what is down.">
        <span tabIndex={0} className="inline-flex h-9 items-center gap-1.5 rounded-control px-1.5 text-data hover:bg-raised">
          <StatusDot tone="fault" shape="alert" label="Worker health unavailable" />
        </span>
      </Tooltip>
    );
  }
  if (!data) return null;
  const { worker, llm } = data;
  const age = worker.age_seconds === null ? "no heartbeat yet" : `last heartbeat ${formatSpan(worker.age_seconds * 1000)} ago`;
  const problems = worker.problems ?? [];
  const over = llm.today_usd >= llm.budget_usd;
  return (
    <>
      <Tooltip
        content={
          <>
            Worker {worker.healthy ? "healthy" : "not healthy"}, {age}.
            {problems.length > 0 && ` ${problems.join("; ")}.`} {FEED[feed]}
          </>
        }
      >
        <span tabIndex={0} className="inline-flex h-9 items-center gap-1.5 rounded-control px-1.5 text-data hover:bg-raised">
          {worker.healthy ? (
            <StatusDot tone="gain" shape="on" label="Worker healthy" pulse />
          ) : (
            <StatusDot tone="fault" shape="alert" label="Worker not healthy" />
          )}
          {!worker.healthy && <span className="whitespace-nowrap max-sm:sr-only">worker down</span>}
        </span>
      </Tooltip>
      <Tooltip
        content={`Model spend today against the daily budget${llm.hard_stop ? "; runs stop when it is reached" : ""}.`}
      >
        <span tabIndex={0} className="hidden h-9 items-center gap-1 rounded-control px-1.5 text-data whitespace-nowrap hover:bg-raised sm:inline-flex">
          {over && <Icon name="warn" size={14} className="text-signal" />}
          {usd.format(llm.today_usd)}
          <span className="hidden text-muted xl:inline">of {usd.format(llm.budget_usd)}</span>
        </span>
      </Tooltip>
    </>
  );
}

/** Attention items of the Desk plus the proposals waiting in Review. It leads to the Desk's
 * list, or to Review when proposals are all that waits. */
function AttentionCount() {
  const { data } = useQuery(deskAttentionQuery);
  const items = data?.length ?? 0;
  const proposals = useOpenProposals();
  const notes = useOpenNotes();
  const skills = useStagedSkillVersions();
  const count = items + proposals + notes + skills;
  const parts = [
    ...(items > 0 ? [`${items} ${items === 1 ? "item needs" : "items need"} attention`] : []),
    ...(proposals > 0 ? [`${proposals} ${proposals === 1 ? "proposal waits" : "proposals wait"} in Review`] : []),
    ...(notes > 0 ? [`${notes} proposed ${notes === 1 ? "note waits" : "notes wait"} in Review`] : []),
    ...(skills > 0 ? [`${skills} staged skill ${skills === 1 ? "version waits" : "versions wait"} in Review`] : []),
  ];
  const label = parts.length === 0 ? "Nothing needs attention" : parts.join(", ");
  const review = items === 0 && proposals + notes + skills > 0;
  return (
    <Tooltip content={label}>
      <Link to={review ? "/review" : "/"} hash={review ? undefined : "attention"} aria-label={label} className="inline-flex h-9 min-w-9 items-center justify-center gap-1.5 rounded-control px-2 text-data hover:bg-raised">
        <Icon name="flag" className={count > 0 ? "text-signal" : "text-muted"} />
        <span className={cx("font-data", count > 0 ? "font-semibold" : "text-muted")}>{count}</span>
      </Link>
    </Tooltip>
  );
}

/** Opens and closes the chat dock. Absent without chat, and on the /chat page (which is the chat). */
function ChatButton() {
  const chat = useChatUi();
  const onChatPage = useRouterState({ select: (state) => state.location.pathname === "/chat" });
  if (!chat.available || onChatPage) return null;
  return <IconButton icon="chat" label={chat.open ? "Close chat" : "Open chat"} aria-pressed={chat.open} aria-keyshortcuts="Meta+. Control+." onClick={chat.toggle} className="max-sm:hidden" />;
}

interface TopBarProps {
  feed: FeedStatus;
  onSearch: () => void;
}

export function TopBar({ feed, onSearch }: TopBarProps) {
  const me = useMe();
  return (
    <header className="flex h-bar shrink-0 items-center gap-3 border-b border-line bg-surface px-3 sm:px-4 xl:grid xl:grid-cols-[minmax(0,1fr)_minmax(16rem,40rem)_minmax(0,1fr)] xl:gap-6">
      <div className="flex shrink-0 items-center gap-3">
        <Link to="/" aria-label="Sova, go to the Desk" className="rounded-cell text-title leading-none font-semibold tracking-[-0.02em]">
          sova
        </Link>
        <Badge title="Paper trading only. No order reaches a broker.">Paper</Badge>
      </div>

      <button
        type="button"
        onClick={onSearch}
        aria-label="Search and commands"
        aria-keyshortcuts="Meta+K Control+K"
        className="flex h-9 min-w-0 flex-1 items-center gap-2.5 rounded-control border border-line bg-bg px-3 text-ui text-muted hover:border-muted hover:text-text max-sm:ml-auto max-sm:w-9 max-sm:flex-none max-sm:justify-center max-sm:px-0 xl:w-full"
      >
        <Icon name="search" />
        <span className="hidden min-w-0 flex-1 truncate text-left sm:block">Search instruments, calls, themes, reports</span>
        <kbd className="hidden sm:inline-flex">{MOD_K}</kbd>
      </button>

      <div className="flex min-w-0 shrink-0 items-center justify-end gap-1 sm:gap-2">
        <SessionRibbon />
        {me.is_admin && <WorkerStatus feed={feed} />}
        {me.sections.includes("performance") && <AttentionCount />}
        <ChatButton />
        <span className="hidden sm:inline-flex lg:hidden">
          <AppearanceMenu trigger={<IconButton icon="palette" label="Appearance" />} />
        </span>
        <span className="inline-flex lg:hidden">
          <UserMenu />
        </span>
      </div>
    </header>
  );
}
