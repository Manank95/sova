import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { explainError } from "../../api/errors";
import { themesQuery } from "../../api/intel";
import { EmptyState, ErrorState, Panel, SkeletonRows, Untrusted } from "../../ui";
import { DelayNote } from "../intel/IntelFrame";
import { ThemeExposure } from "../themes/ThemeExposure";
import { Stage, Watch } from "../themes/cells";

const SHOWN = 5;

/** The five active themes with the most events in the last 72 hours. */
export default function ActiveThemes() {
  const { data, error, isPending, refetch } = useQuery(themesQuery("active"));
  const top = [...(data?.items ?? [])].sort((a, b) => b.events_72h - a.events_72h).slice(0, SHOWN);
  return (
    <Panel
      title="Active themes"
      meta={data ? `top ${top.length} of ${data.items.length} by events in the last 72 hours` : undefined}
      actions={
        <Link to="/themes" className="text-data text-accent underline underline-offset-2">
          All themes
        </Link>
      }
    >
      {isPending && <SkeletonRows rows={SHOWN} label="Loading active themes" />}
      {error && <ErrorState compact explanation={explainError(error, "Active themes")} onRetry={() => void refetch()} />}
      {data && top.length === 0 && (
        <EmptyState compact title="No theme is active">
          Themes appear here when the theme map groups triaged events into a story.
        </EmptyState>
      )}
      {data?.delayed_until && (
        <div className="pb-1.5">
          <DelayNote until={data.delayed_until} />
        </div>
      )}
      {top.length > 0 && (
        <ul aria-label="Active themes" className="m-0 flex list-none flex-col divide-y divide-line p-0">
          {top.map((theme) => (
            <li key={theme.id} className="grid grid-cols-[minmax(0,1fr)] items-center gap-x-4 gap-y-1 py-1.5 first:pt-0 last:pb-0 sm:grid-cols-[minmax(0,1fr)_auto_auto] xl:grid-cols-[minmax(0,1fr)_auto_auto_auto]">
              <div className="flex min-w-0 flex-col gap-0.5">
                {/* Model-written title: text only. */}
                <Link to="/themes/$id" params={{ id: theme.id }} search={{}} className="text-ui font-semibold break-words underline decoration-line underline-offset-2 hover:decoration-text">
                  <Untrusted>{theme.title}</Untrusted>
                </Link>
                <span className="flex flex-wrap items-center gap-x-2 font-data text-data text-muted">
                  <Stage row={theme} />
                </span>
              </div>
              <span className="font-data text-data whitespace-nowrap">
                {theme.events_72h} <span className="text-muted">events, 72 h</span>
              </span>
              <span className="font-data text-data">
                <Watch row={theme} delayed={Boolean(data?.delayed_until)} />
              </span>
              {theme.exposure && (
                <span className="sm:col-span-3 xl:col-span-1">
                  <ThemeExposure bar={theme.exposure} />
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}
