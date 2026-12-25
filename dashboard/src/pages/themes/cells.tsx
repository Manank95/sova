import type { ThemeRow } from "../../api/types";
import { humanize } from "../../lib/format";
import { Badge } from "../../ui";
import { watchWords } from "./words";

/** The watch hit rate: the resolved rate first, what is still open beneath it. */
export function Watch({ row, delayed = false }: { row: Pick<ThemeRow, "watch" | "analysis_withheld"> & { watch_steered?: number }; delayed?: boolean }) {
  const steered = row.watch_steered ?? 0;
  const words = watchWords(row.watch);
  // No rate under a plan delay means "withheld", not "none issued": the API sends null for both.
  if (!words) return <span className="text-muted">{row.analysis_withheld || delayed ? "not on your plan yet" : "no watch items yet"}</span>;
  return (
    <span className="flex flex-col whitespace-nowrap">
      <span>{words.headline}</span>
      <span className="text-muted">
        {words.open}
        {/* A rate that rests on owner notes is not the analyst's own record (M4). */}
        {steered > 0 && (
          <>
            {", "}
            <span data-steered title={`${steered} of this theme's watch items ${steered === 1 ? "was" : "were"} written with owner notes in the prompt`}>
              {steered} with owner notes
            </span>
          </>
        )}
      </span>
    </span>
  );
}

/** What each stage of a story means, for the "?" beside the column. */
export const STAGE_NOTE = "How far along the analyst thinks the story is: emerging, accelerating, peaking, then fading. Near the peak most of the move is usually already in prices.";

/** The analyst's stage for the theme, and its status when it is not active. */
export function Stage({ row }: { row: Pick<ThemeRow, "stage" | "status" | "analysis_withheld"> }) {
  return (
    <span className="flex flex-wrap items-center gap-1.5">
      {row.stage ? <Badge>{humanize(row.stage)}</Badge> : <span className="text-muted">{row.analysis_withheld ? "not on your plan yet" : "not analysed"}</span>}
      {row.status !== "active" && <Badge>{row.status}</Badge>}
    </span>
  );
}
