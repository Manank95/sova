import { useQuery } from "@tanstack/react-query";
import { Link, useRouterState } from "@tanstack/react-router";
import type { FeedStatus } from "../api/activityFeed";
import { deskAttentionQuery, opsHealthQuery } from "../api/queries";
import { formatSpan } from "../lib/format";
import { useTheme } from "../theme/ThemeProvider";
import { Badge, cx, Icon, IconButton, StatusDot, Tooltip } from "../ui";
import { useChatUi } from "./chat/ChatUi";
import { useMe } from "./MeContext";
import { useOpenNotes, useOpenProposals, useStagedSkillVersions } from "./proposals/useOpenProposals";
import { SessionRibbon } from "./SessionRibbon";
import { displayLockReason } from "./useDisplaySync";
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
        <span tabIndex={0} className="inline-flex items-center gap-1.5 rounded-cell text-data">
          <StatusDot tone="fault" shape="alert" label="Worker health unavailable" />
          <span className="hidden text-muted xl:inline">worker unknown</span>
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
        <span tabIndex={0} className="inline-flex items-center gap-1.5 rounded-cell text-data">
          {worker.healthy ? (
            <StatusDot tone="gain" shape="on" label="Worker healthy" pulse />
          ) : (
            <StatusDot tone="fault" shape="alert" label="Worker not healthy" />
          )}
          <span className="hidden text-muted xl:inline">{worker.healthy ? "worker" : "worker down"}</span>
        </span>
      </Tooltip>
      <Tooltip
        content={`Model spend today against the daily budget${llm.hard_stop ? "; runs stop when it is reached" : ""}.`}
      >
        <span tabIndex={0} className="hidden items-center gap-1 rounded-cell font-data text-data sm:inline-flex">
          {over && <Icon name="warn" size={14} className="text-signal" />}
          {usd.format(llm.today_usd)}
          <span className="text-muted">of {usd.format(llm.budget_usd)}</span>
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
      <Link to={review ? "/review" : "/"} hash={review ? undefined : "attention"} aria-label={label} className="inline-flex h-control items-center gap-1 rounded-control px-1.5 text-data hover:bg-raised">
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
  const { theme, setTheme } = useTheme();
  const night = theme.mode === "night";
  // The mode is part of the Display choice, which is saved to the viewer's own account: off
  // while someone is previewed, and the button says so.
  const locked = displayLockReason(me);
  const modeLabel = night ? "Switch to day" : "Switch to night";
  return (
    <header className="flex min-h-bar flex-wrap items-center gap-x-3 gap-y-1 border-b border-line bg-surface px-3 py-1">
      <Link to="/" aria-label="Sova, go to the Desk" className="rounded-cell text-title leading-none font-semibold">
        sova
      </Link>
      <Badge title="Paper trading only. No order reaches a broker.">Paper</Badge>

      <div className="relative order-last w-full overflow-x-auto lg:order-none lg:ml-2 lg:w-auto lg:flex-1">
        <SessionRibbon />
      </div>

      <div className="ml-auto flex items-center gap-2">
        <button
          type="button"
          onClick={onSearch}
          aria-label="Search and commands"
          aria-keyshortcuts="Meta+K Control+K"
          className="inline-flex h-control items-center gap-2 rounded-control border border-line bg-bg px-2 text-ui text-muted hover:border-muted"
        >
          <Icon name="search" />
          <span className="hidden xl:inline">Search</span>
          <kbd className="hidden sm:inline">{MOD_K}</kbd>
        </button>
        {me.is_admin && <WorkerStatus feed={feed} />}
        {me.sections.includes("performance") && <AttentionCount />}
        <ChatButton />
        <IconButton
          icon={night ? "sun" : "moon"}
          label={locked ? `${modeLabel}: not available. ${locked}` : modeLabel}
          aria-disabled={locked !== null}
          onClick={() => locked === null && setTheme({ mode: night ? "day" : "night" })}
          className={locked ? "opacity-50" : undefined}
        />
        <UserMenu />
      </div>
    </header>
  );
}
