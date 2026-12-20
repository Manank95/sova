import type { ProposalOut } from "../../api/types";
import { isolate, Untrusted } from "../../ui";
import { proposedAction } from "./words";

/** A piece of a proposal's name: our own words, or a name we did not write. */
type Part = string | { untrusted: string };

/** A merge target's title without the "keep: " / "drop: " the server puts before it. */
function targetTitle(proposal: ProposalOut, side: "keep" | "drop"): string | null {
  const target = (proposal.targets ?? []).find((ref) => ref.label.startsWith(`${side}:`));
  return target ? target.label.slice(side.length + 1).trim() || target.id : null;
}

/**
 * The name of a proposal in our words, with each name it acts on kept apart. The server's
 * `summary` is never shown as one string: a theme title in it could reorder the words of the
 * sentence around it.
 */
function parts(proposal: ProposalOut): Part[] {
  const action = proposedAction(proposal);
  if (action.kind === "theme_merge") {
    const keep = targetTitle(proposal, "keep");
    const drop = targetTitle(proposal, "drop");
    return keep && drop ? ["Merge theme ", { untrusted: drop }, " into ", { untrusted: keep }] : ["Merge two themes"];
  }
  if (action.kind === "set_target") return ["Set the allocation target of ", { untrusted: action.strategy }, ` to ${action.target}%`];
  if (action.kind === "pause") return ["Pause ", { untrusted: action.strategy }];
  if (action.kind === "resume") return ["Resume ", { untrusted: action.strategy }];
  if (action.kind === "flatten") return ["Flatten ", { untrusted: action.strategy }, " (close every position, cancel queued buys)"];
  return [{ untrusted: proposal.summary }];
}

/** The heading of a proposal card or dialog. */
export function ProposalTitle({ proposal }: { proposal: ProposalOut }) {
  return (
    <>
      {parts(proposal).map((part, index) => (typeof part === "string" ? part : <Untrusted key={index}>{part.untrusted}</Untrusted>))}
    </>
  );
}

/** The same name as plain text (a toast, a quoted sentence), each foreign name isolated. */
export function titleText(proposal: ProposalOut): string {
  return parts(proposal)
    .map((part) => (typeof part === "string" ? part : isolate(part.untrusted)))
    .join("");
}
