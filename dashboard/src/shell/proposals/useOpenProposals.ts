import { useQuery } from "@tanstack/react-query";
import { memoryCountQuery, openProposalsQuery, proposalsQuery, reviewInboxQuery } from "../../api/queries";
import type { ProposalOut } from "../../api/types";
import { canControl } from "../controls";
import { useMe } from "../MeContext";

/**
 * Every proposal the owner may read: the ones still waiting (asked for on their own, so none
 * falls off the newest-200 list) and then the list of every state, each proposal once. The
 * list decides loading and failure; when the waiting ones cannot be read the list stands alone.
 */
export function useProposals() {
  const me = useMe();
  const enabled = canControl(me);
  const list = useQuery({ ...proposalsQuery, enabled });
  const open = useQuery({ ...openProposalsQuery, enabled });
  let items: ProposalOut[] | undefined;
  if (list.data) {
    // The list is the newer read of a proposal both hold only when it says it was decided.
    const byId = new Map(list.data.items.map((item) => [item.id, item]));
    const waiting = (open.data?.items ?? []).filter((item) => !byId.has(item.id));
    items = [...list.data.items, ...waiting];
  }
  return { items, list };
}

/** How many proposals wait for the owner's decision. Zero for anyone else, without asking. */
export function useOpenProposals(): number {
  const me = useMe();
  const { data } = useQuery({ ...proposalsQuery, enabled: canControl(me), select: (proposals) => proposals.open });
  return data ?? 0;
}

/** How many proposed owner notes wait for the viewer's decision (M4). Zero without memory on
 * the plan, without asking. While the owner previews someone, that person's count: what
 * they would see. */
export function useOpenNotes(): number {
  const me = useMe();
  const { data } = useQuery({ ...memoryCountQuery, enabled: me.memory === true, select: (notes) => notes.open });
  return data ?? 0;
}

/** How many skill versions the weekly review staged and wait for the owner (M5). Zero for
 * anyone else, without asking; zero too when the inbox cannot be read. */
export function useStagedSkillVersions(): number {
  const me = useMe();
  const { data } = useQuery({ ...reviewInboxQuery, enabled: canControl(me), select: (inbox) => inbox.skill_versions });
  return data ?? 0;
}
