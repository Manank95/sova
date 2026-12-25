import type { SwarmNote } from "../../api/types";

/** The importance from which research opens, on the 0 to 1 scale of the API. */
export const IMPORTANT = 0.6;

/** 0 to 1 as people read it: 0 to 100. */
export const outOf100 = (value: number) => Math.round(Math.max(0, Math.min(1, value)) * 100);

/** The queue's own reason in the page's words and scale; a reason we do not know is kept. */
function reasonWords(reason: string): string {
  const low = /^importance ([\d.]+) is below the swarm bar ([\d.]+)$/.exec(reason);
  if (low) return `importance ${outOf100(Number(low[1]))} is below the ${outOf100(Number(low[2]))} that research needs`;
  return reason;
}

/** What the research queue did with an event, as a short annotation. */
export function swarmWords(note: SwarmNote): string {
  const boosted = note.watch_boosted ? ", moved up by a watch list hit" : "";
  switch (note.state) {
    case "opened":
      return `picked up for research${boosted}`;
    case "queued":
      return `waiting for research${boosted}`;
    case "skipped":
      return `skipped: ${reasonWords(note.reason) || "dropped from the queue"}`;
    case "not_queued":
      return `not researched: ${reasonWords(note.reason) || "not important enough"}`;
    case "none":
      return reasonWords(note.reason) || "not scored yet";
  }
}

/** "3 outlets", "1 source": how widely an event was carried. */
export function carriedBy(outlets: number, sourceCount: number): string {
  if (outlets > 1) return `${outlets} outlets`;
  return sourceCount > 1 ? `${sourceCount} documents, 1 outlet` : "1 outlet";
}
