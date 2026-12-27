import { getRouteApi } from "@tanstack/react-router";
import { lazy, Suspense, useState } from "react";
import type { EventFilters } from "../api/intel";
import type { NewsSearch, NewsTab } from "../router";
import { Button, cx, GLOSSARY, Help, Panel, TabPanel, Tabs } from "../ui";
import { IntelFrame } from "./intel/IntelFrame";
import { Filters, sinceOf } from "./news/Filters";
import { Sources } from "./news/Sources";
import { Stream } from "./news/Stream";
import { TopNews } from "./news/TopNews";
import { IMPORTANT } from "./news/words";

const LivePlayer = lazy(() => import("./news/LivePlayer"));

const route = getRouteApi("/news");
const TABS: readonly { value: NewsTab; label: string }[] = [
  { value: "stream", label: "Latest" },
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
  const clear = () => patch({ min: undefined, range: undefined, theme: undefined, symbol: undefined, country: undefined, source: undefined, type: undefined, q: undefined, triage: undefined });
  const filtered = Object.values(filters).some((value) => value !== undefined);
  return (
    <Tabs label="News sections" value={tab} onValueChange={(value) => void navigate({ search: (previous) => ({ ...previous, tab: value === "stream" ? undefined : (value as NewsTab) }) })} tabs={TABS}>
      <TabPanel value="stream">
        <div className="flex flex-col gap-gap">
          {/* Someone who filters has said what matters to them; the panel steps aside. */}
          {!filtered && <TopNews onAll={() => patch({ min: IMPORTANT })} />}
          <Panel title={search.triage === "waiting" ? "Not scored yet" : search.triage === "all" ? "All news" : "Latest news"} meta="newest first" actions={<Help about="Importance">{GLOSSARY.importance.text}</Help>} flush>
            <Filters search={search} onChange={patch} onClear={clear} />
            <Stream filters={filters} onClear={clear} />
          </Panel>
        </div>
      </TabPanel>
      <TabPanel value="sources">{tab === "sources" && <Sources />}</TabPanel>
    </Tabs>
  );
}

/** News (plan §6.4): what came in, how much it matters, and where it came from. */
export default function News() {
  // null until first opened: after that, whichever button replaced the pressed one takes the focus.
  const [live, setLive] = useState<boolean | null>(null);
  return (
    <IntelFrame
      page="news"
      lead="What came in, scored from 0 to 100 for how much it could move markets."
      actions={
        !live && (
          <Button icon="play" autoFocus={live === false} onClick={() => setLive(true)}>
            Watch live news
          </Button>
        )
      }
    >
      {/* While it plays the video has a narrow column of its own, which stays in view as the
          news scrolls; closed, the news has the whole width. Above the news on a narrow page. */}
      <div className={cx("grid min-w-0 items-start gap-gap", live && "@min-[56rem]:grid-cols-[minmax(0,1fr)_20rem]")}>
        {live && (
          <div className="min-w-0 @min-[56rem]:sticky @min-[56rem]:top-pad @min-[56rem]:order-last">
            <Suspense fallback={null}>
              <LivePlayer onClose={() => setLive(false)} />
            </Suspense>
          </div>
        )}
        <div className="min-w-0">
          <Page />
        </div>
      </div>
    </IntelFrame>
  );
}
