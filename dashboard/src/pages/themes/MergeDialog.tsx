import { useState } from "react";
import { mergeThemes } from "../../api/mutate";
import type { DuplicateSide, MergeCheck, ThemeDuplicate } from "../../api/types";
import { useControl } from "../../shell/controls";
import { ConfirmDialog, Untrusted } from "../../ui";

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
const facts = (side: DuplicateSide) => `${plural(side.events, "event", "events")}, ${plural(side.open_calls, "open call", "open calls")}`;

/**
 * What a theme merge does to the end and what it leaves behind. `dropped` is the theme that
 * goes dormant and its open calls, when the screen knows them.
 */
export function mergeWords(dropped: { ref: string; openCalls: number } | null): string {
  const left = dropped
    ? dropped.openCalls > 0
      ? `Its ${plural(dropped.openCalls, "open call", "open calls")} and its watch items stay under ${dropped.ref}'s id, with its analyses and GDELT readings.`
      : `${dropped.ref} has no open call; its watch items, analyses and GDELT readings stay under its id.`
    : "The dropped theme's open calls, watch items, analyses and GDELT readings stay under its own id.";
  // Only said when there are such calls (or when their number is not known).
  const scoring = !dropped || dropped.openCalls > 0 ? " Those calls keep scoring and keep counting toward the dropped theme's exposure, which is not capped once it is dormant." : "";
  return `The dropped theme's events are filed under the kept theme (events it already has are skipped) and the kept theme's first-seen and last-event dates widen to cover both. The dropped theme goes dormant, is marked as merged, and is never offered to the theme map again. ${left}${scoring} A theme that still has open positions or unfilled buys bought for its calls cannot be the one dropped. There is no un-merge.`;
}

interface MergeDialogProps {
  /** The pair as the panel showed it when Merge was pressed. */
  pair: ThemeDuplicate;
  /** The same pair as the list holds it now; null once it is no longer listed. */
  live: ThemeDuplicate | null;
  onClose: () => void;
}

type Side = "a" | "b";
const SIDES: readonly Side[] = ["a", "b"];
const other = (side: Side): Side => (side === "a" ? "b" : "a");
/** The server's verdict on keeping `side` and retiring the other into it. */
/** Why a direction is refused, in the server's words, without a closing full stop. */
export const refusal = (check: MergeCheck): string => (check.blocked_by ?? "the server gave no reason").replace(/\.\s*$/, "");
export const checkOf = (pair: ThemeDuplicate, side: Side) => (side === "a" ? pair.merge_keep_a : pair.merge_keep_b);

function changed(opened: ThemeDuplicate, live: ThemeDuplicate | null): string | null {
  if (!live) return "This pair is no longer listed as possible duplicates: one of the two may already have been merged.";
  const moved = SIDES.filter((side) => live[side].events !== opened[side].events || live[side].open_calls !== opened[side].open_calls);
  const verdict = SIDES.filter((side) => checkOf(live, side).allowed !== checkOf(opened, side).allowed);
  if (moved.length === 0 && verdict.length === 0) return null;
  const parts = [
    ...moved.map((side) => `${live[side].theme.ref} has ${facts(live[side])}`),
    ...verdict.map((side) => (checkOf(live, side).allowed ? `keeping ${live[side].theme.ref} is allowed again` : `keeping ${live[side].theme.ref} is refused: ${refusal(checkOf(live, side))}`)),
  ];
  return `Now: ${parts.join("; ")}.`;
}

/**
 * Merge two themes that tell the same story. The text states what `sova themes merge` does to
 * the end and what it leaves behind (lessons/0028); the counts are the ones the panel showed
 * when the dialog opened, and a change since then blocks the submit until it is reopened. A
 * direction the server would refuse (`merge_keep_a` / `merge_keep_b`) cannot be chosen and
 * says why; a refusal at submit keeps the dialog open with the server's words.
 */
export function MergeDialog({ pair, live, onClose }: MergeDialogProps) {
  const control = useControl();
  const [keep, setKeep] = useState<Side | null>(null);
  const kept = keep ? pair[keep] : null;
  const dropped = keep ? pair[other(keep)] : null;
  const check = keep ? checkOf(pair, keep) : null;
  return (
    <ConfirmDialog
      open
      onOpenChange={(open) => !open && onClose()}
      title="Merge two themes"
      description={mergeWords(dropped && check ? { ref: dropped.theme.ref, openCalls: check.drop_open_calls } : null)}
      confirmLabel="Merge themes"
      danger
      ready={keep !== null && check?.allowed === true}
      stale={changed(pair, live)}
      onConfirm={(reason, attemptKey) => control(mergeThemes({ keep: kept!.theme.id, drop: dropped!.theme.id, reason }), attemptKey, "Themes merged")}
    >
      <fieldset className="m-0 flex min-w-0 flex-col gap-1.5 border-0 p-0">
        <legend className="mb-1 p-0 text-ui font-semibold">Which theme stays</legend>
        {SIDES.map((side) => {
          const verdict = checkOf(pair, side);
          return (
            <label key={side} className={`flex items-start gap-2 rounded-control border border-line px-2.5 py-1.5 has-checked:border-text has-checked:bg-raised ${verdict.allowed ? "cursor-pointer" : "cursor-not-allowed"}`}>
              <input type="radio" name="keep" value={side} checked={keep === side} disabled={!verdict.allowed} onChange={() => setKeep(side)} className="mt-1 accent-(--sv-accent)" />
              <span className="flex min-w-0 flex-col">
                {/* Model-written title: text only. */}
                <Untrusted className="text-ui font-semibold [overflow-wrap:anywhere]">{pair[side].theme.title}</Untrusted>
                <span className="font-data text-data text-muted">
                  {pair[side].theme.ref}, {facts(pair[side])}
                </span>
                {!verdict.allowed && (
                  <span className="text-data">
                    Cannot be the one that stays: {refusal(verdict)}.
                  </span>
                )}
              </span>
            </label>
          );
        })}
      </fieldset>
      {kept && dropped && (
        <p className="m-0 text-ui">
          Keeps {kept.theme.ref} and retires {dropped.theme.ref} into it.
        </p>
      )}
    </ConfirmDialog>
  );
}
