import type { Me } from "../api/types";
import { humanize } from "../lib/format";
import { Button, Icon, Untrusted } from "../ui";
import { useMe } from "./MeContext";
import { hasIntelligence } from "./nav";
import { useViewAs } from "./UserMenu";

/**
 * What the previewed person has, in the words of `/me` as it answers for them: the plan, the
 * sections in force (already without calls, themes and news when the plan switches
 * intelligence off), the report kinds, whether amounts are hidden, and chat.
 */
export function accessWords(me: Me): string[] {
  const kinds = me.report_kinds.includes("*") ? "all" : me.report_kinds.length === 0 ? "none" : me.report_kinds.join(", ");
  return [
    `Plan: ${me.plan}`,
    `Sections: ${me.sections.length === 0 ? "none" : me.sections.map(humanize).join(", ")}`,
    ...(hasIntelligence(me) ? [] : ["Intelligence: off in this plan"]),
    `Report kinds: ${kinds}`,
    `Amounts: ${me.hide_amounts ? "hidden" : "shown"}`,
    `Chat: ${me.capabilities.chat?.enabled === true ? "in the plan (off during a preview)" : "not in the plan"}`,
  ];
}

/** Stays on screen for as long as an admin is previewing another user's access. */
export function ViewAsBanner() {
  const me = useMe();
  const viewAs = useViewAs();
  if (!me.viewing_as) return null;
  return (
    <div role="status" className="flex flex-wrap items-center gap-x-3 gap-y-1 bg-signal px-3 py-1 text-ui text-signal-ink">
      <Icon name="eye" className="shrink-0" />
      <span className="min-w-0 flex-1">
        <span className="font-semibold">
          Previewing as <Untrusted>{me.viewing_as.display_name}</Untrusted>.
        </span>{" "}
        Every screen shows exactly what they would see.
        <span data-access className="block text-data [overflow-wrap:anywhere]">
          {accessWords(me).join(" · ")}
        </span>
      </span>
      <Button variant="secondary" onClick={() => viewAs(null)}>
        Exit preview
      </Button>
    </div>
  );
}
