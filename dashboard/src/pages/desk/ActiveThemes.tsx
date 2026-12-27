import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { explainError } from "../../api/errors";
import { themesQuery } from "../../api/intel";
import type { ThemeRow } from "../../api/types";
import { EmptyState, ErrorState, Panel, SkeletonRows, Untrusted } from "../../ui";
import { DelayNote } from "../intel/IntelFrame";
import { Stage } from "../themes/cells";
import { watchWords } from "../themes/words";

const SHOWN = 5;

/** How the theme's own predictions have done, in one phrase; nothing when there are none. */
function watchLine(theme: ThemeRow): string {
  const resolved = theme.watch ? theme.watch.hit + theme.watch.missed : 0;
  return resolved > 0 ? `${theme.watch!.hit} of ${resolved} expected signs came` : "";
}

/** The five active themes with the most events in the last 72 hours. Exposure and what is
 * still open are on the theme's page. */
export default function ActiveThemes() {
  const { data, error, isPending, refetch } = useQuery(themesQuery("active"));
  const top = [...(data?.items ?? [])].sort((a, b) => b.events_72h - a.events_72h).slice(0, SHOWN);
  return (
    <Panel
      title="Active themes"
      hint={data ? `top ${top.length} of ${data.items.length} by events in the last 72 hours` : undefined}
      actions={
        <Link to="/themes" className="text-data text-accent hover:underline hover:underline-offset-4">
          All themes
        </Link>
      }
      flush
      className="h-full"
    >
      {isPending && (
        <div className="p-pad">
          <SkeletonRows rows={SHOWN} label="Loading active themes" />
        </div>
      )}
      {error && (
        <div className="p-pad">
          <ErrorState compact explanation={explainError(error, "Active themes")} onRetry={() => void refetch()} />
        </div>
      )}
      {data && top.length === 0 && (
        <div className="p-pad">
          <EmptyState compact title="No theme is active">
            A theme appears here when several pieces of news turn out to be one story.
          </EmptyState>
        </div>
      )}
      {data?.delayed_until && (
        <div className="px-pad pt-3">
          <DelayNote until={data.delayed_until} />
        </div>
      )}
      {top.length > 0 && (
        <ul aria-label="Active themes" className="m-0 flex list-none flex-col divide-y divide-line p-0">
          {top.map((theme) => (
            <li key={theme.id} className="flex items-start gap-3 px-pad py-item">
              <span className="flex min-w-0 flex-1 flex-col gap-1">
                {/* Model-written title: text only. */}
                <Link to="/themes/$id" params={{ id: theme.id }} search={{}} className="line-clamp-2 text-ui break-words hover:underline hover:underline-offset-4">
                  <Untrusted>{theme.title}</Untrusted>
                </Link>
                <span title={watchWords(theme.watch)?.open} className="text-data text-muted">
                  {[`${theme.events_72h} events`, watchLine(theme)].filter(Boolean).join(", ")}
                </span>
              </span>
              <Stage row={theme} />
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}
