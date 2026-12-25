import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useState, type ReactElement } from "react";
import { setViewAs } from "../api/client";
import { keys, usersQuery } from "../api/queries";
import { Icon, Menu, MenuItem, MenuNote, MenuSeparator, MenuSub } from "../ui";
import { useMe } from "./MeContext";

function initials(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  return (words.length > 1 ? words[0]![0]! + words[words.length - 1]![0]! : name.slice(0, 2)).toUpperCase();
}

/** Starts or ends an admin's preview of another user. The cache is emptied, not just marked
 * stale, so nothing fetched as one identity stays on screen for the other. */
export function useViewAs(): (userId: string | null) => void {
  const client = useQueryClient();
  return (userId) => {
    setViewAs(userId);
    client.removeQueries({ predicate: (query) => query.queryKey[0] !== keys.me[0] });
    void client.invalidateQueries();
  };
}

export function Avatar({ name }: { name: string }) {
  return (
    <span aria-hidden="true" className="inline-flex size-8 shrink-0 items-center justify-center rounded-full border border-line bg-raised text-meta leading-none font-semibold text-text">
      {initials(name)}
    </span>
  );
}

/** Who is signed in, display settings, and (for an admin) "View as". */
export function UserMenu({ trigger, side, align }: { trigger?: ReactElement; side?: "bottom" | "right" | "top"; align?: "start" | "end" }) {
  const me = useMe();
  const navigate = useNavigate();
  const viewAs = useViewAs();
  const [opened, setOpened] = useState(false);
  const canPreview = me.is_admin && !me.viewing_as;
  const users = useQuery({ ...usersQuery, enabled: canPreview && opened });
  const others = users.data?.filter((user) => user.id !== me.user.id && user.is_active !== false) ?? [];
  const shown = me.viewing_as ?? me.user;

  return (
    <Menu
      onOpenChange={(open) => open && setOpened(true)}
      side={side}
      align={align}
      trigger={
        trigger ?? (
          <button type="button" aria-label={`Account: ${shown.display_name}`} className="inline-flex shrink-0 rounded-full">
            <Avatar name={shown.display_name} />
          </button>
        )
      }
    >
      <MenuNote>
        <span className="block text-ui font-semibold text-text">{me.user.display_name}</span>
        {me.user.email}
        <span className="block">Plan: {me.plan}</span>
      </MenuNote>
      <MenuSeparator />
      <MenuItem onSelect={() => void navigate({ to: "/settings/display" })}>
        <Icon name="sliders" className="text-muted" />
        Display settings
      </MenuItem>
      {canPreview && (
        <MenuSub label="View as">
          {users.isPending && <MenuNote>Loading people</MenuNote>}
          {users.isError && <MenuNote>The list of people did not load. Close and reopen this menu to retry.</MenuNote>}
          {users.isSuccess && others.length === 0 && (
            <MenuNote>No one else has an account yet. The owner adds people with the sova users add command (in a terminal); the Access screen arrives with logins.</MenuNote>
          )}
          {others.map((user) => (
            <MenuItem key={user.id} onSelect={() => viewAs(user.id)}>
              {user.display_name}
            </MenuItem>
          ))}
        </MenuSub>
      )}
      {me.viewing_as && <MenuItem onSelect={() => viewAs(null)}>Exit preview</MenuItem>}
    </Menu>
  );
}
