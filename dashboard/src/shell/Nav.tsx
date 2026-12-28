import { Fragment } from "react";
import { Link, useNavigate, useRouterState } from "@tanstack/react-router";
import { intelPagesFor } from "../pages/intel/sections";
import { Count, cx, Icon, Menu, MenuItem, Tooltip, type IconName } from "../ui";
import { AppearanceMenu } from "./AppearanceMenu";
import { useChatUi } from "./chat/ChatUi";
import { useMe } from "./MeContext";
import { destinationsFor, PHONE_TABS, RAIL_GROUPS, type Destination } from "./nav";
import { useOpenNotes, useOpenProposals, useStagedSkillVersions } from "./proposals/useOpenProposals";
import { Avatar, UserMenu } from "./UserMenu";
import { useRail } from "./useRail";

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

interface RailLinkProps {
  to: string;
  icon: IconName;
  label: string;
  current: boolean;
  waiting?: number;
  open: boolean;
}

function RailLink({ to, icon, label, current, waiting = 0, open }: RailLinkProps) {
  const name = waiting > 0 ? `${label}, ${waiting} waiting` : label;
  const link = (
    <Link to={to} aria-current={current ? "page" : undefined} aria-label={name} className={cx(ITEM, "relative h-9 gap-3 px-3.5", current && CURRENT)}>
      {current && <span aria-hidden="true" className="absolute inset-y-0 left-0 w-0.5 bg-text" />}
      <Icon name={icon} size={18} />
      {open && <span className="min-w-0 flex-1 truncate">{label}</span>}
      {waiting > 0 && (open ? <Count value={waiting} signal /> : <span data-waiting aria-hidden="true" className="absolute top-1.5 right-2.5 size-2 rounded-full bg-signal" />)}
    </Link>
  );
  return open ? link : <Tooltip content={name}>{link}</Tooltip>;
}

const FOOT = "flex h-9 w-full items-center gap-3 rounded-control px-3.5 text-ui text-muted hover:bg-raised hover:text-text data-[state=open]:bg-raised data-[state=open]:text-text";

/** Left rail, from 1024 px: destinations in groups with the Intelligence pages listed one by
 * one, then the look, the settings and the account. The button folds it to icons. */
export function Rail() {
  const me = useMe();
  const path = usePath();
  const waiting = useWaiting();
  const { open, toggle } = useRail();
  const listed = destinationsFor(me);
  const shown = me.viewing_as ?? me.user;
  return (
    <div className={cx("hidden shrink-0 flex-col border-r border-line bg-surface transition-[width] duration-200 ease-out lg:flex", open ? "w-rail" : "w-rail-icons")}>
      <nav aria-label="Main" className="sv-scroll flex min-h-0 flex-1 flex-col gap-0.5 overflow-x-hidden overflow-y-auto p-2">
        {RAIL_GROUPS.map((group) => {
          const members = group.ids.flatMap((id) => listed.filter((destination) => destination.id === id));
          if (members.length === 0) return null;
          return (
            <Fragment key={group.label ?? "main"}>
              {group.label &&
                (open ? <p className="m-0 mt-4 mb-1 flex items-center gap-1.5 px-3.5 text-meta text-muted">{group.icon && <Icon name={group.icon} size={14} />}{group.label}</p> : <hr aria-hidden="true" className="mx-3 my-2 border-0 border-t border-line" />)}
              {members.map((destination) =>
                destination.id === "intelligence" ? (
                  intelPagesFor(me).map((page) => <RailLink key={page.id} to={page.to} icon={page.id} label={page.label} current={path === page.to || path.startsWith(`${page.to}/`)} open={open} />)
                ) : (
                  <RailLink key={destination.id} to={destination.to} icon={destination.icon} label={destination.label} current={destination.owns(path)} waiting={waiting(destination)} open={open} />
                ),
              )}
            </Fragment>
          );
        })}
      </nav>
      <div className="flex flex-col gap-0.5 border-t border-line p-2">
        <AppearanceMenu
          side="right"
          align="end"
          trigger={
            <button type="button" aria-label="Appearance" title={open ? undefined : "Appearance"} className={FOOT}>
              <Icon name="palette" size={18} />
              {open && <span className="flex-1 text-left">Appearance</span>}
              {open && <Icon name="chevronRight" size={14} />}
            </button>
          }
        />
        <RailLink to="/settings/display" icon="settings" label="Settings" current={path.startsWith("/settings")} open={open} />
        <UserMenu
          side="right"
          align="end"
          trigger={
            <button type="button" aria-label={`Account: ${shown.display_name}`} title={open ? undefined : shown.display_name} className={cx(FOOT, "h-12", open ? "px-2" : "justify-center px-0")}>
              <Avatar name={shown.display_name} />
              {open && (
                <span className="min-w-0 flex-1 text-left leading-tight">
                  <span className="block truncate font-semibold text-text">{shown.display_name}</span>
                  <span className="block truncate text-meta">{me.viewing_as ? "previewing" : `${me.plan} plan`}</span>
                </span>
              )}
              {open && <Icon name="upDown" size={14} />}
            </button>
          }
        />
        <button type="button" onClick={toggle} aria-expanded={open} aria-label={open ? "Collapse the menu" : "Expand the menu"} title={open ? undefined : "Expand the menu"} className={FOOT}>
          <Icon name={open ? "railClose" : "railOpen"} size={18} />
          {open && "Collapse"}
        </button>
      </div>
    </div>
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
            <Icon name={destination.icon} size={16} />
            {destination.label}
            {waiting(destination) > 0 && <Count value={waiting(destination)} signal />}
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
