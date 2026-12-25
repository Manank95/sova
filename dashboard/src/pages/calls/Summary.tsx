import type { ScoreboardBy, ScoreboardOut } from "../../api/types";
import { Accuracy, accuracyOf, BETTER, StatTile, TileRow } from "../../ui";
import { useRowNames } from "./names";
import { verdictOf } from "./scoreWords";

/** Fewer scored calls than this and "most accurate" would be luck. */
const ENOUGH = 50;

/** The scoreboard in four figures: is any of it better than guessing. */
export function Summary({ data, by }: { data: ScoreboardOut; by: ScoreboardBy }) {
  const nameOf = useRowNames(by, data.rows);
  const forecasters = data.rows.filter((row) => !row.is_baseline);
  const scored = forecasters.filter((row): row is typeof row & { brier: number } => row.scored > 0 && row.brier !== null);
  const better = scored.filter((row) => accuracyOf(row.brier, data.reference_brier) >= BETTER);
  const tested = scored.filter((row) => (row.baselines ?? []).some((rule) => rule.comparison === "paired"));
  const beating = tested.filter((row) => (row.baselines ?? []).filter((rule) => rule.comparison === "paired").every((rule) => verdictOf(rule) === "ahead"));
  const best = scored.filter((row) => row.scored >= ENOUGH).sort((a, b) => a.brier - b.brier)[0];
  const calls = scored.reduce((sum, row) => sum + row.scored, 0);
  const open = forecasters.reduce((sum, row) => sum + row.open, 0);
  const who = by === "strategy" ? "strategies" : "forecasters";
  if (scored.length === 0) return null;
  return (
    <TileRow label="In short">
      <StatTile label="Better than a coin flip" term="accuracy" sub={`${who} with scored calls`}>
        {better.length} of {scored.length}
      </StatTile>
      <StatTile label="Clearly beat their simple rule" term="baseline" sub={tested.length > 0 ? `${who} with a rule to compare with` : "no fair comparison yet"}>
        {beating.length} of {tested.length}
      </StatTile>
      {best && (
        <StatTile label="Most accurate so far" sub={`${nameOf(best)}, ${best.scored} scored calls`}>
          <Accuracy compact brier={best.brier} reference={data.reference_brier} subject={nameOf(best)} />
        </StatTile>
      )}
      <StatTile label="Calls scored" sub={`${open} still open, simple rules left out`}>
        {calls}
      </StatTile>
    </TileRow>
  );
}
