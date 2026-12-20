import { Link, useNavigate, useRouterState } from "@tanstack/react-router";
import { cx, Icon, Menu, MenuItem, Tooltip } from "../ui";
import { useChatUi } from "./chat/ChatUi";
import { useMe } from "./MeContext";
import { destinationsFor, PHONE_TABS, type Destination } from "./nav";
import { useOpenNotes, useOpenProposals, useStagedSkillVersions } from "./proposals/useOpenProposals";

function usePath(): string {
  return useRouterState({ select: (state) => state.location.pathname });
}

const ITEM = "flex items-center gap-2.5 rounded-control text-ui text-muted hover:bg-raised hover:text-text";
// The current page is marked by weight, the text colour and a bar; amber stays reserved.
const CURRENT = "bg-raised font-semibold text-text";

/** The number waiting at a destination: open proposals, proposed notes and staged skill
 * versions on Review. */
function useWaiting(): (destination: Destination) => number {
  const proposals = useOpenProposals();
  const notes = useOpenNotes();
  const skills = useStagedSkillVersions();
  return (destination) => (destination.id === "review" ? proposals + notes + skills : 0);
}

const waitingLabel = (destination: Destination, waiting: number) => (waiting > 0 ? `${destination.label}, ${waiting} waiting` : destination.label);

function RailLink({ destination, current, waiting }: { destination: Destination; current: boolean; waiting: number }) {
  const link = (
    <Link
      to={destination.to}
      aria-current={current ? "page" : undefined}
      aria-label={waitingLabel(destination, waiting)}
      className={cx(ITEM, "relative h-control px-3 xl:px-2.5", current && CURRENT)}
    >
      {current && <span aria-hidden="true" className="absolute top-1 bottom-1 left-0 w-0.5 rounded-full bg-text" />}
      <Icon name={destination.icon} className="shrink-0" />
      <span className="hidden xl:inline">{destination.label}</span>
      {waiting > 0 && (
        <span data-waiting className="absolute top-0.5 right-0.5 rounded-cell bg-signal px-1 font-data text-data leading-tight font-semibold text-signal-ink xl:static xl:ml-auto">
          {waiting}
        </span>
      )}
    </Link>
  );
  // Icons-only rail (1024-1439): the name appears on hover and focus.
  return <Tooltip content={waitingLabel(destination, waiting)}>{link}</Tooltip>;
}

/** Left rail: labels from 1440 px, icons from 1024 px, absent below that. */
export function Rail() {
  const me = useMe();
  const path = usePath();
  const waiting = useWaiting();
  return (
    <nav aria-label="Main" className="hidden w-rail-icons shrink-0 flex-col gap-0.5 border-r border-line p-1.5 lg:flex xl:w-rail">
      {destinationsFor(me).map((destination) => (
        <RailLink key={destination.id} destination={destination} current={destination.owns(path)} waiting={waiting(destination)} />
      ))}
    </nav>
  );
}

/** Top navigation for 640-1023 px. */
export function TopNav() {
  const me = useMe();
  const path = usePath();
  const waiting = useWaiting();
  return (
    <nav aria-label="Main" className="hidden gap-0.5 overflow-x-auto border-b border-line px-2 py-1 sm:flex lg:hidden">
      {destinationsFor(me).map((destination) => {
        const current = destination.owns(path);
        return (
          <Link
            key={destination.id}
            to={destination.to}
            aria-current={current ? "page" : undefined}
            aria-label={waitingLabel(destination, waiting(destination))}
            className={cx(ITEM, "h-control shrink-0 px-2.5", current && CURRENT)}
          >
            {destination.label}
            {waiting(destination) > 0 && <span className="rounded-cell bg-signal px-1 font-data text-data font-semibold text-signal-ink">{waiting(destination)}</span>}
          </Link>
        );
      })}
    </nav>
  );
}

const TAB = "flex h-bar min-w-0 flex-1 flex-col items-center justify-center gap-0.5 text-data text-muted";

/** Phone tab bar: Desk, Portfolio, Intelligence, Chat when the plan has it, and More. */
export function BottomTabs() {
  const me = useMe();
  const chat = useChatUi();
  const waiting = useWaiting();
  const path = usePath();
  const navigate = useNavigate();
  const all = destinationsFor(me);
  const tabs = all.filter((destination) => PHONE_TABS.includes(destination.id));
  const more = all.filter((destination) => !PHONE_TABS.includes(destination.id));
  const moreCurrent = more.some((destination) => destination.owns(path));
  return (
    <nav aria-label="Main" className="flex border-t border-line bg-surface sm:hidden">
      {tabs.map((destination) => {
        const current = destination.owns(path);
        return (
          <Link
            key={destination.id}
            to={destination.to}
            aria-current={current ? "page" : undefined}
            className={cx(TAB, current && "font-semibold text-text")}
          >
            <Icon name={destination.icon} />
            {destination.label}
          </Link>
        );
      })}
      {chat.available && (
        <button type="button" onClick={chat.toggle} aria-pressed={chat.open || path === "/chat"} className={cx(TAB, path === "/chat" && "font-semibold text-text")}>
          <Icon name="chat" />
          Chat
        </button>
      )}
      {more.length > 0 && (
        <Menu
          trigger={
            <button type="button" className={cx(TAB, moreCurrent && "font-semibold text-text")}>
              <Icon name="more" />
              More
            </button>
          }
        >
          {more.map((destination) => (
            <MenuItem key={destination.id} onSelect={() => void navigate({ to: destination.to })}>
              <Icon name={destination.icon} />
              {waitingLabel(destination, waiting(destination))}
            </MenuItem>
          ))}
        </Menu>
      )}
    </nav>
  );
}
