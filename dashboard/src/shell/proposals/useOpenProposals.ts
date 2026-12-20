import { useQuery } from "@tanstack/react-query";
import { memoryCountQuery, proposalsQuery, reviewInboxQuery } from "../../api/queries";
import { canControl } from "../controls";
import { useMe } from "../MeContext";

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
