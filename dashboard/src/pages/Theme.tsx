import { useQuery } from "@tanstack/react-query";
import { getRouteApi, Link } from "@tanstack/react-router";
import { ApiError } from "../api/client";
import { explainError, isInvalidRequest } from "../api/errors";
import { themeQuery } from "../api/intel";
import type { ThemeDetail } from "../api/types";
import { formatDate, formatRelative, formatShortStamp, humanize } from "../lib/format";
import { useNow } from "../lib/useNow";
import type { ThemeTab } from "../router";
import { useChainParam } from "../shell/audit/chainRef";
import { AskButton } from "../shell/chat/ChatUi";
import { useMe } from "../shell/MeContext";
import { DataTable, EmptyState, ErrorState, Icon, Panel, SkeletonRows, TabPanel, Tabs, Untrusted } from "../ui";
import { THEME_LEDGER_COLUMNS } from "./calls/ledgerColumns";
import { IntelFrame, Notes } from "./intel/IntelFrame";
import { OpenInGraph } from "./shared/OpenInGraph";
import { AttentionPanel } from "./theme/AttentionPanel";
import { CausalChain } from "./theme/CausalChain";
import { EventsTab } from "./theme/EventsTab";
import { History } from "./theme/History";
import { Instruments } from "./theme/Instruments";
import { Positions } from "./theme/Positions";
import { WatchList } from "./theme/WatchList";
import { EXPOSURE_NOTE, ThemeExposure } from "./themes/ThemeExposure";
import { Stage } from "./themes/cells";

const route = getRouteApi("/themes/$id");
const LINK = "text-accent underline underline-offset-2";

function Facts({ theme }: { theme: ThemeDetail }) {
  const now = useNow();
  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 font-data text-data text-muted">
        <Stage row={theme} />
        <span>{theme.ref}</span>
        <span>
          {theme.events} events, {theme.events_72h} in the last 72 hours
        </span>
        <span>
          first seen {formatDate(theme.first_seen_at)}, last event {formatRelative(theme.last_event_at, now)}
        </span>
        <span>{theme.last_analysed_at ? `analysed ${formatShortStamp(theme.last_analysed_at)}` : "not analysed yet"}</span>
      </div>
      {theme.merged_into && (
        <p className="m-0 flex items-start gap-1.5 text-ui">
          <Icon name="info" size={14} className="mt-0.5 shrink-0 text-info" />
          <span>
            Merged into{" "}
            <Link to="/themes/$id" params={{ id: theme.merged_into.id }} search={{}} className={LINK}>
              <Untrusted>{theme.merged_into.title}</Untrusted>
            </Link>
            {theme.merged_at && ` on ${formatDate(theme.merged_at)}`}. Its events are filed there; its own calls, watch items and readings stay on this page.
          </span>
        </p>
      )}
      {(theme.merged_from ?? []).length > 0 && (
        <p className="m-0 text-data text-muted">
          Absorbed by merge:{" "}
          {(theme.merged_from ?? []).map((from, index) => (
            <span key={from.id}>
              {index > 0 && ", "}
              <Link to="/themes/$id" params={{ id: from.id }} search={{}} className="underline underline-offset-2">
                <Untrusted>{from.title}</Untrusted>
              </Link>
            </span>
          ))}
        </p>
      )}
      {theme.reactivated_at && <p className="m-0 text-data text-muted">Went dormant and came back on {formatDate(theme.reactivated_at)}.</p>}
    </div>
  );
}

function Overview({ theme }: { theme: ThemeDetail }) {
  const me = useMe();
  const chain = useChainParam();
  const withNews = me.sections.includes("news");
  const affected = theme.affected ?? [];
  const outliers = theme.outliers ?? [];
  const steps = theme.causal_chain ?? [];
  const history = theme.history ?? [];
  return (
    <div className="grid gap-gap lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)] lg:items-start">
      <div className="flex min-w-0 flex-col gap-gap">
        {theme.analysis_withheld ? (
          <Panel title="Analysis">
            <EmptyState compact icon="clock" title="The latest analysis is not available on your plan yet">
              The summary, causal chain, affected instruments and watch list appear once your plan's delay has passed. Events, calls and readings older than the delay are shown below.
            </EmptyState>
          </Panel>
        ) : (
          <>
            <Panel title="Main cause">
              {/* Model-written: text only. */}
              {theme.summary ? <p className="m-0 max-w-measure text-body break-words">{theme.summary}</p> : <p className="m-0 text-ui text-muted">The analyst has not read this theme yet.</p>}
              {theme.previous_reading && (
                <details className="mt-3 text-data">
                  <summary className={LINK}>The reading before this one, {formatShortStamp(theme.previous_reading.at)}</summary>
                  <div className="mt-1.5 flex max-w-measure flex-col gap-1 border-l-2 border-line pl-2">
                    <p className="m-0 text-ui font-semibold break-words">{theme.previous_reading.title}</p>
                    <p className="m-0 text-muted">{theme.previous_reading.stage ? `Stage then: ${humanize(theme.previous_reading.stage)}` : "No stage recorded"}</p>
                    {theme.previous_reading.summary && <p className="m-0 text-ui break-words">{theme.previous_reading.summary}</p>}
                  </div>
                </details>
              )}
            </Panel>
            {steps.length > 0 && (
              <Panel title="Causal chain" meta={`${steps.length} steps`}>
                <CausalChain steps={steps} />
              </Panel>
            )}
            <Panel title="Watch list">
              <WatchList theme={theme} withNews={withNews} />
            </Panel>
          </>
        )}
        {theme.calls && (
          <Panel title="Calls made for this theme" meta={String(theme.calls.length)} flush>
            <DataTable
              label="Calls made for this theme"
              columns={THEME_LEDGER_COLUMNS}
              rows={theme.calls}
              rowKey={(row) => row.id}
              onRowClick={(row) => chain.open("prediction", row.id)}
              rowActionLabel="Show the audit chain"
              empty={
                <div className="p-pad">
                  <EmptyState compact title="The analyst has made no call for this theme">
                    A call appears here when an analysis ends in a prediction.
                  </EmptyState>
                </div>
              }
            />
          </Panel>
        )}
        {withNews && history.length > 0 && (
          <Panel title="History links" meta={`${history.length} earlier events`}>
            <History links={history} />
          </Panel>
        )}
      </div>
      <div className="flex min-w-0 flex-col gap-gap">
        <Panel title="GDELT attention">
          <AttentionPanel attention={theme.attention} series={theme.attention_series ?? []} />
        </Panel>
        {(theme.exposure || theme.positions) && (
          <Panel title="In the book">
            <div className="flex flex-col gap-2">
              {theme.exposure && <ThemeExposure bar={theme.exposure} />}
              {theme.positions && <Positions positions={theme.positions} />}
              {theme.exposure && <p className="m-0 text-data text-muted">{EXPOSURE_NOTE}</p>}
            </div>
          </Panel>
        )}
        {affected.length > 0 && (
          <Panel title="Affected instruments" meta={String(affected.length)}>
            <Instruments items={affected} label="Affected instruments" />
          </Panel>
        )}
        {outliers.length > 0 && (
          <Panel title="Outliers" meta="not moving as the story says">
            <Instruments items={outliers} label="Outliers" />
          </Panel>
        )}
        <Notes notes={[...(theme.notes ?? []), ...(theme.withheld ?? []).map((entry) => `Not part of your access: ${entry}`)]} />
      </div>
    </div>
  );
}

function Page() {
  const me = useMe();
  const { id } = route.useParams();
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const { data, error, isPending, refetch } = useQuery(themeQuery(id));
  const tabs: { value: ThemeTab; label: string }[] = [{ value: "overview", label: "Overview" }, ...(me.sections.includes("news") ? [{ value: "events" as const, label: "Events" }] : [])];
  const tab = tabs.some((entry) => entry.value === search.tab) ? search.tab! : "overview";

  if (isPending) {
    return (
      <>
        <h1 className="sr-only">Theme</h1>
        <SkeletonRows rows={8} label="Loading the theme" />
      </>
    );
  }
  if (error instanceof ApiError && error.status === 404) {
    return (
      <EmptyState title="There is no such theme" action={<Link to="/themes" className={LINK}>See all themes</Link>}>
        It does not exist, or it is not visible on your plan: the link may be mistyped, or the theme is newer than your plan's delay allows.
      </EmptyState>
    );
  }
  if (error) {
    return (
      <ErrorState explanation={explainError(error, "This theme")} onRetry={isInvalidRequest(error) ? undefined : () => void refetch()}>
        <Link to="/themes" className={LINK}>
          Back to all themes
        </Link>
      </ErrorState>
    );
  }
  return (
    <>
      <div className="flex flex-col gap-1.5">
        <nav aria-label="Breadcrumb" className="text-data text-muted">
          <Link to="/themes" className="underline underline-offset-2 hover:text-text">
            Themes
          </Link>
        </nav>
        {/* Model-written title: text only. */}
        <div className="flex flex-wrap items-start gap-x-4 gap-y-1">
          <h1 className="m-0 min-w-0 flex-1 basis-60 text-title font-semibold [overflow-wrap:anywhere]">
            <Untrusted>{data.title}</Untrusted>
          </h1>
          <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <OpenInGraph type="theme" id={data.id} />
            <Link to="/map" search={{ layer: "themes", theme: data.id }} className="inline-flex items-center gap-1 text-ui text-accent underline underline-offset-2">
              Show on the map
            </Link>
            <AskButton refs={[{ kind: "theme", id: data.id }]} />
          </span>
        </div>
        <Facts theme={data} />
      </div>
      <Tabs label="Theme sections" value={tab} onValueChange={(value) => void navigate({ search: { tab: value === "overview" ? undefined : (value as ThemeTab) } })} tabs={tabs}>
        <TabPanel value="overview">
          <Overview theme={data} />
        </TabPanel>
        {me.sections.includes("news") && <TabPanel value="events">{tab === "events" && <EventsTab id={id} />}</TabPanel>}
      </Tabs>
    </>
  );
}

/** One theme (plan §6.4): the story, what to watch for, what it has moved, what rides on it. */
export default function Theme() {
  return (
    <IntelFrame page="themes" bare>
      <Page />
    </IntelFrame>
  );
}
