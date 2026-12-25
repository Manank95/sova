import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { getRouteApi, Link } from "@tanstack/react-router";
import { ApiError } from "../api/client";
import { explainError, isInvalidRequest } from "../api/errors";
import { themeQuery } from "../api/intel";
import type { ThemeDetail } from "../api/types";
import { formatDate, formatRelative, formatShortStamp, formatStamp, humanize } from "../lib/format";
import { useNow } from "../lib/useNow";
import type { ThemeTab } from "../router";
import { useChainParam } from "../shell/audit/chainRef";
import { AskButton } from "../shell/chat/ChatUi";
import { useMe } from "../shell/MeContext";
import { DataTable, Disclosure, EmptyState, ErrorState, Help, Icon, PageHeader, Panel, SkeletonRows, TabPanel, Tabs, Untrusted } from "../ui";
import { THEME_LEDGER_COLUMNS } from "./calls/ledgerColumns";
import { IntelFrame, Notes } from "./intel/IntelFrame";
import { ACTION_LINK, OpenInGraph } from "./shared/OpenInGraph";
import { AttentionPanel } from "./theme/AttentionPanel";
import { CausalChain } from "./theme/CausalChain";
import { EventsTab } from "./theme/EventsTab";
import { History } from "./theme/History";
import { Instruments } from "./theme/Instruments";
import { Positions } from "./theme/Positions";
import { WatchList } from "./theme/WatchList";
import { Stage } from "./themes/cells";
import { EXPOSURE_NOTE, ThemeExposure } from "./themes/ThemeExposure";

const route = getRouteApi("/themes/$id");
const LINK = "text-accent underline underline-offset-2";
const CRUMBS = [{ label: "Themes", to: "/themes" }];

/** The facts under the title, in one line. */
function Facts({ theme }: { theme: ThemeDetail }) {
  const now = useNow();
  return (
    <>
      <Stage row={theme} />
      <span>
        {theme.events} news items, {theme.events_72h} in the last 3 days
      </span>
      <span title={formatStamp(theme.last_event_at)}>newest {formatRelative(theme.last_event_at, now)}</span>
      <span>followed since {formatDate(theme.first_seen_at)}</span>
      <span>{theme.last_analysed_at ? `analysed ${formatShortStamp(theme.last_analysed_at)}` : "not analysed yet"}</span>
      <span>{theme.ref}</span>
    </>
  );
}

/** What happened to the theme itself: merged away, merged into, back from dormant. */
function Fate({ theme }: { theme: ThemeDetail }) {
  const from = theme.merged_from ?? [];
  if (!theme.merged_into && from.length === 0 && !theme.reactivated_at) return null;
  return (
    <div className="flex flex-col gap-1.5">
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
      {from.length > 0 && (
        <p className="m-0 text-data text-muted">
          Absorbed by merge:{" "}
          {from.map((entry, index) => (
            <span key={entry.id}>
              {index > 0 && ", "}
              <Link to="/themes/$id" params={{ id: entry.id }} search={{}} className="underline underline-offset-2">
                <Untrusted>{entry.title}</Untrusted>
              </Link>
            </span>
          ))}
        </p>
      )}
      {theme.reactivated_at && <p className="m-0 text-data text-muted">Went quiet and came back on {formatDate(theme.reactivated_at)}.</p>}
    </div>
  );
}

/** The first screen: what the story is and how it got here, beside what it moves and what the
 * book has on it. */
function Story({ theme }: { theme: ThemeDetail }) {
  const affected = theme.affected ?? [];
  const outliers = theme.outliers ?? [];
  const steps = theme.causal_chain ?? [];
  const inBook = theme.exposure || theme.positions;
  const effect = affected.length > 0 || outliers.length > 0;
  const before = theme.previous_reading;
  return (
    <div className={effect ? "grid gap-gap lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)] lg:items-start" : "grid gap-gap"}>
      <div className="flex min-w-0 flex-col gap-gap">
        {theme.analysis_withheld ? (
          <Panel title="What is going on">
            <EmptyState compact icon="clock" title="The latest analysis is not available on your plan yet">
              The summary, causal chain, affected instruments and watch list appear once your plan's delay has passed. Events, calls and readings older than the delay are shown below.
            </EmptyState>
          </Panel>
        ) : (
          <Panel title="What is going on">
            {/* Model-written: text only. */}
            {theme.summary ? <p className="m-0 max-w-measure text-body break-words">{theme.summary}</p> : <p className="m-0 text-ui text-muted">The analyst has not read this theme yet.</p>}
            {steps.length > 0 && (
              <section aria-label="How it got here" className="mt-6">
                <h3 className="m-0 mb-3 text-ui font-semibold">How it got here</h3>
                <CausalChain steps={steps} />
              </section>
            )}
            {before && (
              <Disclosure className="mt-4" summary={`What the analyst said before, ${formatShortStamp(before.at)}`}>
                <div className="flex max-w-measure flex-col gap-1.5">
                  <p className="m-0 text-ui font-semibold break-words">{before.title}</p>
                  <p className="m-0 text-data text-muted">{before.stage ? `Stage then: ${humanize(before.stage)}` : "No stage recorded"}</p>
                  {before.summary && <p className="m-0 text-ui break-words">{before.summary}</p>}
                </div>
              </Disclosure>
            )}
          </Panel>
        )}
        {inBook && (
          <Panel title="Money on it" actions={theme.exposure && <Help about="Money on it">{EXPOSURE_NOTE}</Help>}>
            <div className="flex flex-col gap-4">
              {theme.exposure && <ThemeExposure bar={theme.exposure} wide />}
              {theme.positions && <Positions positions={theme.positions} />}
            </div>
          </Panel>
        )}
      </div>
      {effect && (
        <div className="flex min-w-0 flex-col gap-gap">
          {affected.length > 0 && (
            <Panel title="What it should move" hint="The direction the analyst expects, and why.">
              <Instruments items={affected} label="Affected instruments" />
            </Panel>
          )}
          {outliers.length > 0 && (
            <Panel title="Not moving as the story says">
              <Instruments items={outliers} label="Outliers" />
            </Panel>
          )}
        </div>
      )}
    </div>
  );
}

function Calls({ calls }: { calls: NonNullable<ThemeDetail["calls"]> }) {
  const chain = useChainParam();
  return (
    <Panel title="Calls made for this theme" hint="Predictions the analyst made from this story. Open one to see why." flush>
      <DataTable
        label="Calls made for this theme"
        columns={THEME_LEDGER_COLUMNS}
        rows={calls}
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
  );
}

/** Everything the first screen leads to, one tab each. */
function Sections({ theme }: { theme: ThemeDetail }) {
  const me = useMe();
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const withNews = me.sections.includes("news");
  const history = theme.history ?? [];
  const tabs: { value: ThemeTab; label: string; count?: number; body: () => ReactNode }[] = [];
  if (!theme.analysis_withheld) {
    tabs.push({
      value: "watch",
      label: "What to watch for",
      body: () => (
        <Panel title="Watch list" hint="What should happen next if the story is right. A headline that matches an item in time is a hit.">
          <WatchList theme={theme} withNews={withNews} />
        </Panel>
      ),
    });
  }
  if (theme.calls) tabs.push({ value: "calls", label: "Calls", count: theme.calls.length, body: () => <Calls calls={theme.calls!} /> });
  if (withNews) tabs.push({ value: "events", label: "Events", body: () => <EventsTab id={theme.id} /> });
  tabs.push({
    value: "coverage",
    label: "Press coverage",
    body: () => (
      <Panel title="How much the press writes about it">
        <AttentionPanel attention={theme.attention} series={theme.attention_series ?? []} />
      </Panel>
    ),
  });
  if (withNews && history.length > 0) {
    tabs.push({
      value: "history",
      label: "Earlier events",
      count: history.length,
      body: () => (
        <Panel title="Earlier events behind it" hint="Older news the analyst named as a cause or a precedent, and what it teaches.">
          <History links={history} />
        </Panel>
      ),
    });
  }
  const tab = tabs.find((entry) => entry.value === search.tab) ?? tabs[0]!;
  const choose = (value: string) => {
    void navigate({ search: (previous) => ({ ...previous, tab: value === tabs[0]!.value ? undefined : (value as ThemeTab) }), replace: true });
  };
  return (
    <Tabs label="Theme sections" value={tab.value} onValueChange={choose} tabs={tabs}>
      {tabs.map((entry) => (
        <TabPanel key={entry.value} value={entry.value}>
          {entry.value === tab.value && entry.body()}
        </TabPanel>
      ))}
    </Tabs>
  );
}

function Page() {
  const { id } = route.useParams();
  const { data, error, isPending, refetch } = useQuery(themeQuery(id));

  if (isPending) {
    return (
      <>
        <PageHeader title="Theme" crumbs={CRUMBS} />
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
      <PageHeader
        crumbs={CRUMBS}
        // Model-written title: text only.
        title={<Untrusted className="[overflow-wrap:anywhere]">{data.title}</Untrusted>}
        meta={<Facts theme={data} />}
        actions={
          <>
            <OpenInGraph type="theme" id={data.id} button />
            <Link to="/map" search={{ layer: "themes", theme: data.id }} className={ACTION_LINK}>
              <Icon name="map" />
              Show on the map
            </Link>
            <AskButton refs={[{ kind: "theme", id: data.id }]} />
          </>
        }
      />
      <Fate theme={data} />
      <Story theme={data} />
      <Sections theme={data} />
      <Notes notes={[...(data.notes ?? []), ...(data.withheld ?? []).map((entry) => `Not part of your access: ${entry}`)]} />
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
