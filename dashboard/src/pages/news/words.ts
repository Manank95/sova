import type { SwarmNote } from "../../api/types";

/** What the research queue did with an event, as a short annotation. */
export function swarmWords(note: SwarmNote): string {
  const boosted = note.watch_boosted ? ", priority raised by a watch hit" : "";
  switch (note.state) {
    case "opened":
      return `swarm opened${boosted}`;
    case "queued":
      return `queued for research${boosted}`;
    case "skipped":
      return `skipped: ${note.reason || "dropped from the queue"}`;
    case "not_queued":
      return `not queued: ${note.reason || "below the bar"}`;
    case "none":
      return note.reason || "not triaged yet";
  }
}

/** "3 outlets", "1 source": how widely an event was carried. */
export function carriedBy(outlets: number, sourceCount: number): string {
  if (outlets > 1) return `${outlets} outlets`;
  return sourceCount > 1 ? `${sourceCount} documents, 1 outlet` : "1 outlet";
}
