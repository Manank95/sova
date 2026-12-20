import { getRouteApi } from "@tanstack/react-router";
import type { EventFilters } from "../api/intel";
import type { NewsSearch, NewsTab } from "../router";
import { Panel, TabPanel, Tabs } from "../ui";
import { IntelFrame } from "./intel/IntelFrame";
import { Filters, sinceOf } from "./news/Filters";
import { Sources } from "./news/Sources";
import { Stream } from "./news/Stream";

const route = getRouteApi("/news");
const TABS: readonly { value: NewsTab; label: string }[] = [
  { value: "stream", label: "Stream" },
  { value: "sources", label: "Sources" },
];

function Page() {
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const patch = (next: Partial<NewsSearch>) => void navigate({ search: (previous) => ({ ...previous, ...next }), replace: true });
  const tab = search.tab ?? "stream";
  const filters: EventFilters = {
    since: sinceOf(search.range),
    min_importance: search.min,
    theme: search.theme,
    symbol: search.symbol,
    country: search.country,
    source: search.source,
    type: search.type,
    q: search.q,
    triaged: search.triage === "waiting" ? "false" : search.triage,
  };
  return (
    <Tabs label="News sections" value={tab} onValueChange={(value) => void navigate({ search: (previous) => ({ ...previous, tab: value === "stream" ? undefined : (value as NewsTab) }) })} tabs={TABS}>
      <TabPanel value="stream">
        <Panel title={search.triage === "waiting" ? "Waiting for triage" : search.triage === "all" ? "All events" : "Triaged events"} meta="newest first, your time" flush>
          <Filters search={search} onChange={patch} />
          <Stream filters={filters} onClear={() => patch({ min: undefined, range: undefined, theme: undefined, symbol: undefined, country: undefined, source: undefined, type: undefined, q: undefined, triage: undefined })} />
        </Panel>
      </TabPanel>
      <TabPanel value="sources">{tab === "sources" && <Sources />}</TabPanel>
    </Tabs>
  );
}

/** News (plan §6.4): what came in, what triage made of it, and where it came from. */
export default function News() {
  return (
    <IntelFrame page="news" lead="Every event with triage's reading of it: how much it matters, what it touches, and whether a research swarm picked it up.">
      <Page />
    </IntelFrame>
  );
}
