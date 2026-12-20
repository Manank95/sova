import { useQuery } from "@tanstack/react-query";
import { proposalsQuery } from "../../api/queries";
import { canControl } from "../controls";
import { useMe } from "../MeContext";

/** How many proposals wait for the owner's decision. Zero for anyone else, without asking. */
export function useOpenProposals(): number {
  const me = useMe();
  const { data } = useQuery({ ...proposalsQuery, enabled: canControl(me), select: (proposals) => proposals.open });
  return data ?? 0;
}
