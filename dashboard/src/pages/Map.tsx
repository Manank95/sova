import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { useEffect, useMemo, useRef, type ReactNode } from "react";
import { explainError } from "../api/errors";
import { mapEventsQuery, mapLinksQuery, mapMarketsQuery } from "../api/graph";
import { themesQuery } from "../api/intel";
import type { CountryRef, MapEventsOut, MapLinksOut, MapMarketsOut } from "../api/types";
import { MAP_LAYERS, type MapSearch } from "../router";
import { useMe } from "../shell/MeContext";
import { Button, cx, Disclosure, ErrorState, Panel, Segmented, SkeletonRows, Untrusted } from "../ui";
import { DelayNote, IntelFrame, Notes } from "./intel/IntelFrame";
import { arcGroups, arcPath, arcTitle, type GlobeArc } from "./map/arcs";
import { countryPlaces, countryShapes, drawableLinks, HEAT_STEPS, heatClass, joinByNumeric, moveBound, moveFill, signedPct, touchFill } from "./map/geo";
import { Globe } from "./map/Globe";
import { CurrencyBars, EventsPanel, EventsTable, HeatLegend, MarketPanel, MarketsTable, MoveLegend, RankList, ThemePanel, ThemeTables, TouchLegend, type PanelFrameProps, type RankRow } from "./map/panels";
import { ThemePicker } from "./shared/ThemePicker";

// The world map (plan §9, M6) as a globe with a ranked list beside it. Three layers, each only
// what the stored data supports: event heat by the country a story happened in, the measured
// market move per country, and one theme's countries with its stored links between them. There
// is no layer of money moving: no such data is stored (docs/research/flow-sources-2026-12.md).

const route = getRouteApi("/map");
type Layer = (typeof MAP_LAYERS)[number];
const LAYERS: Record<Layer, { label: string; explains: string; section: string }> = {
  events: { label: "News heat", explains: "Where the important news happened. A stronger colour means more of it.", section: "news" },
  markets: { label: "Market moves", explains: "How each country's main fund or index moved. Green rose, red fell.", section: "performance" },
  themes: { label: "Theme links", explains: "The countries one theme touches, and which of them affects which.", section: "themes" },
};
const RANGES = [
  { value: "24h", label: "24 hours" },
  { value: "7d", label: "7 days" },
  { value: "30d", label: "30 days" },
  { value: "90d", label: "90 days" },
] as const;
const WINDOWS = [
  { value: "1d", label: "1 session" },
  { value: "5d", label: "5 sessions" },
  { value: "20d", label: "20 sessions" },
] as const;
const VIEWS = [
  { value: "map", label: "Globe" },
  { value: "table", label: "Table" },
] as const;
const HOURS = { "24h": 24, "7d": 168, "30d": 720, "90d": 2160 } as const;
const RANKED = 10;
const NAMED = 7;

/** Countries the layer has nothing for, named: a grey country does not say why. */
function Missing({ title, names }: { title: string; names: readonly string[] }) {
  if (names.length === 0) return null;
  return (
    <Disclosure summary={`${title} (${names.length})`}>
      <p className="m-0 max-w-measure text-data text-muted">{names.join(", ")}.</p>
    </Disclosure>
  );
}

/** What a layer draws: everything here changes with its data only, never with the selection. */
interface Drawn {
  fills: Map<string, string>;
  titles: Map<string, string>;
  labels: { numeric: string; text: string }[];
  arcs: GlobeArc[];
  frame?: { key: string; numerics: string[] };
  label: string;
  legend: ReactNode;
  rank: { title: string; hint: string; rows: RankRow[]; diverging?: boolean };
  missing: ReactNode;
  notes?: readonly string[];
  delayedUntil?: string | null;
}

const BLANK: Drawn = { fills: new Map(), titles: new Map(), labels: [], arcs: [], label: "Globe, nothing loaded yet", legend: null, rank: { title: "", hint: "", rows: [] }, missing: null };

function drawEvents(data: MapEventsOut): Drawn {
  const { joined, unplaced } = joinByNumeric(data.countries);
  const fills = new Map<string, string>();
  const titles = new Map<string, string>();
  for (const [numeric, row] of joined) {
    fills.set(numeric, HEAT_STEPS[heatClass(row.score, data.max_score)]!);
    titles.set(numeric, `${row.name}: ${row.events.toLocaleString()} ${row.events === 1 ? "story" : "stories"}, heat ${row.score.toFixed(1)}`);
  }
  const empty = countryShapes()
    .filter((shape) => !shape.numeric || !joined.has(shape.numeric))
    .map((shape) => shape.name)
    .sort();
  const ranked = [...data.countries].sort((a, b) => b.score - a.score);
  return {
    ...BLANK,
    fills,
    titles,
    labels: ranked.slice(0, NAMED).map((row) => ({ numeric: row.numeric.padStart(3, "0"), text: row.name })),
    label: `Globe of news by country, ${data.countries.length} countries with news. ${data.coverage.note}`,
    legend: <HeatLegend data={data} />,
    rank: {
      title: "Where the news is",
      hint: "By heat: how important the stories are, added up",
      rows: ranked.map((row) => ({ code: row.code, name: row.name, value: row.score, figure: row.score.toFixed(1), note: `${row.events.toLocaleString()} ${row.events === 1 ? "story" : "stories"}` })),
    },
    missing: (
      <>
        <p role="note" className="m-0 max-w-measure text-data text-muted">
          {data.coverage.note}
        </p>
        <Missing title="Countries with no news placed in this period" names={empty} />
        <Missing title="Countries with news that are too small for this globe" names={unplaced.map((country) => `${country.name} (${country.events})`)} />
      </>
    ),
    notes: data.notes,
    delayedUntil: data.delayed_until,
  };
}

function drawMarkets(data: MapMarketsOut): Drawn {
  const { joined } = joinByNumeric(data.countries);
  const bound = moveBound(data.countries.map((row) => row.return_pct));
  const fills = new Map<string, string>();
  const titles = new Map<string, string>();
  const has = (value: number | null | undefined): value is number => value !== null && value !== undefined;
  for (const [numeric, row] of joined) {
    if (has(row.return_pct)) fills.set(numeric, moveFill(row.return_pct, bound));
    titles.set(numeric, `${row.name}: ${has(row.return_pct) ? `${signedPct(row.return_pct)} (${row.reference.symbol})` : `no value (${row.missing})`}`);
  }
  const measured = data.countries.filter((row) => has(row.return_pct)).sort((a, b) => b.return_pct! - a.return_pct!);
  const without = data.countries.filter((country) => !has(country.return_pct)).map((country) => `${country.name} (${country.missing})`);
  return {
    ...BLANK,
    fills,
    titles,
    labels: [...measured].sort((a, b) => Math.abs(b.return_pct!) - Math.abs(a.return_pct!)).map((row) => ({ numeric: row.numeric.padStart(3, "0"), text: `${row.name} ${signedPct(row.return_pct, 1)}` })),
    label: `Globe of the market move over ${data.sessions} sessions, ${measured.length} countries measured`,
    legend: <MoveLegend bound={bound} sessions={data.sessions} />,
    rank: {
      title: "Who rose, who fell",
      hint: `Change over ${data.sessions} ${data.sessions === 1 ? "session" : "sessions"}, best first`,
      diverging: true,
      rows: measured.map((row) => ({ code: row.code, name: row.name, value: row.return_pct!, figure: signedPct(row.return_pct), note: row.reference.symbol })),
    },
    missing: (
      <>
        <Missing title="Countries followed, but without a stored price" names={without} />
        <Missing title="Countries in the news with no fund or index set" names={data.without_reference.map((country) => country.name)} />
      </>
    ),
    notes: data.notes,
  };
}

/** `withLinks` is false for a viewer without the news section: the server then sends no link
 * (a link names its event) and says so in `notes`; the screen says that, never "0 links". */
function drawTheme(data: MapLinksOut, withLinks: boolean): Drawn {
  const { joined, unplaced } = joinByNumeric(data.countries);
  const byCode = new Map(data.countries.map((row) => [row.code, row]));
  const nameOf = (code: string) => byCode.get(code)?.name ?? code;
  // Arcs are drawn between countries the globe has a shape for; the rest are counted.
  const { drawn, undrawn } = drawableLinks(data.links, new Set([...joined.values()].map((row) => row.code)));
  const anchors = new Map(countryPlaces().map((place) => [place.shape.numeric, place.anchor]));
  const numericOf = (code: string) => byCode.get(code)?.numeric.padStart(3, "0") ?? "";
  const arcs = arcGroups(drawn).flatMap((group): GlobeArc[] => {
    const [from, to] = [anchors.get(numericOf(group.source)), anchors.get(numericOf(group.target))];
    if (!from || !to) return [];
    return [{ key: group.key, kind: group.kind, count: group.count, twoWay: group.back > 0, title: arcTitle(group, nameOf), ends: [numericOf(group.source), numericOf(group.target)], path: arcPath(from, to, group.kind === "computed" ? 0.8 : 1.25) }];
  });
  const touches = (row: { located: number; mentioned: number }) => row.located + row.mentioned;
  const max = Math.max(0, ...data.countries.map(touches));
  const fills = new Map<string, string>();
  const titles = new Map<string, string>();
  for (const [numeric, row] of joined) {
    fills.set(numeric, touchFill(touches(row), max));
    titles.set(numeric, `${row.name}: ${row.located} from here, ${row.mentioned} naming it`);
  }
  const ranked = [...data.countries].sort((a, b) => touches(b) - touches(a));
  return {
    fills,
    titles,
    arcs,
    labels: ranked.slice(0, NAMED).map((row) => ({ numeric: row.numeric.padStart(3, "0"), text: row.name })),
    frame: { key: data.theme.id, numerics: [...joined.keys()] },
    label: withLinks
      ? `Globe of the theme: ${joined.size} of its ${data.countries.length} countries drawn, and ${arcs.length} ${arcs.length === 1 ? "line" : "lines"} for ${drawn.length} of its ${data.links.length} links between them`
      : `Globe of the theme: ${joined.size} of its ${data.countries.length} countries drawn; the links between them are not part of your access`,
    legend: <TouchLegend links={withLinks} />,
    rank: {
      title: "Countries it touches",
      hint: "By stories from there or naming it",
      rows: ranked.map((row) => ({ code: row.code, name: row.name, value: touches(row), figure: touches(row).toLocaleString() })),
    },
    missing: (
      <>
        <Missing title="Countries of this theme that are too small for this globe" names={unplaced.map((country) => `${country.name} (${touches(country)})`)} />
        {undrawn > 0 && (
          <p className="m-0 max-w-measure text-data text-muted">
            {undrawn} of this theme&rsquo;s {data.links.length} links {undrawn === 1 ? "is" : "are"} not drawn: one end is too small for this globe, or both ends are the same country. The table lists every link.
          </p>
        )}
        <Missing title="Places the theme names that are not one country" names={(data.unmapped ?? []).map((item) => `${item.code}: ${item.why} (${item.events})`)} />
      </>
    ),
    notes: data.notes,
    delayedUntil: data.delayed_until,
  };
}

/** The themes with the most stories, to start from before one is chosen. */
function ThemeChoice({ onPick }: { onPick: (id: string) => void }) {
  const themes = useQuery(themesQuery("active"));
  const rows = [...(themes.data?.items ?? [])].sort((a, b) => b.events - a.events).slice(0, 8);
  return (
    <Panel title="Choose a theme" hint="Its countries light up and its links are drawn between them">
      {themes.isPending && <SkeletonRows rows={5} label="Loading the themes" />}
      {themes.error && <ErrorState compact explanation={explainError(themes.error, "The list of themes")} onRetry={() => void themes.refetch()} />}
      {themes.data && rows.length === 0 && <p className="m-0 text-data text-muted">No theme is active now. Search by title above to open an older one.</p>}
      <ul className="m-0 flex list-none flex-col divide-y divide-line p-0">
        {rows.map((theme) => (
          <li key={theme.id}>
            <button type="button" onClick={() => onPick(theme.id)} className="flex w-full items-baseline gap-3 py-2.5 text-left text-ui underline-offset-4 hover:underline">
              <Untrusted className="line-clamp-2 min-w-0 flex-1 [overflow-wrap:anywhere]">{theme.title}</Untrusted>
              <span className="shrink-0 font-data text-data text-muted">{theme.events} stories</span>
            </button>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

export default function MapPage() {
  const me = useMe();
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const set = (patch: Partial<MapSearch>) => void navigate({ search: (previous) => ({ ...previous, ...patch }), replace: true, resetScroll: false });
  const layers = MAP_LAYERS.filter((layer) => me.sections.includes(LAYERS[layer].section));
  const layer: Layer | undefined = search.layer && layers.includes(search.layer) ? search.layer : layers[0];
  const range = search.range ?? "7d";
  const table = search.view === "table";
  const events = useQuery({ ...mapEventsQuery({ hours: HOURS[range] }), enabled: layer === "events" });
  const markets = useQuery({ ...mapMarketsQuery(search.window ?? "5d"), enabled: layer === "markets" });
  const links = useQuery({ ...mapLinksQuery(search.theme ?? ""), enabled: layer === "themes" && Boolean(search.theme) });
  const current = layer === "events" ? events : layer === "markets" ? markets : links;
  const choosing = layer === "themes" && !search.theme;
  const withLinks = me.sections.includes("news");

  // Rebuilt with the data only: a selection must not hand the globe new colours to draw.
  const drawn = useMemo((): Drawn | null => {
    if (layer === "events") return events.data ? drawEvents(events.data) : null;
    if (layer === "markets") return markets.data ? drawMarkets(markets.data) : null;
    return layer === "themes" && links.data && search.theme ? drawTheme(links.data, withLinks) : null;
  }, [layer, events.data, markets.data, links.data, search.theme, withLinks]);

  // Every layer's data names its countries; the selection is by ISO alpha-2 in the address.
  const known: CountryRef[] = [...(current.data?.countries ?? []), ...(events.data?.countries ?? []), ...(markets.data?.countries ?? []), ...(links.data?.countries ?? [])];
  const selected: CountryRef | undefined = search.country
    ? (known.find((country) => country.code === search.country) ?? { code: search.country, iso3: "", numeric: "", name: search.country })
    : undefined;

  // Choosing a country puts focus on its heading; closing it returns to its row in the ranking, or
  // to the first row for a country further down than the ranking goes.
  const heading = useRef<HTMLHeadingElement>(null);
  const moveFocus = useRef<string | null>(null);
  const select = (code: string | undefined) => {
    moveFocus.current = code ?? search.country ?? null;
    set({ country: code });
  };
  useEffect(() => {
    const code = moveFocus.current;
    if (!code) return;
    moveFocus.current = null;
    if (search.country) heading.current?.focus({ preventScroll: true });
    else (document.querySelector<HTMLElement>(`[data-rank="${code}"]`) ?? document.querySelector<HTMLElement>("[data-rank]"))?.focus({ preventScroll: true });
  }, [search.country]);
  const pickOnGlobe = (numeric: string | undefined) => {
    const code = numeric && known.find((country) => country.numeric.padStart(3, "0") === numeric)?.code;
    if (code || search.country) select(code || undefined);
  };

  const frame: PanelFrameProps = { headingRef: heading, onClose: () => select(undefined) };
  let detail: ReactNode = null;
  if (selected && layer === "events" && events.data) detail = <EventsPanel name={selected.name} row={events.data.countries.find((row) => row.code === selected.code)} code={selected.code} range={range} {...frame} />;
  if (selected && layer === "markets" && markets.data)
    detail = <MarketPanel name={selected.name} row={markets.data.countries.find((row) => row.code === selected.code)} currency={markets.data.currencies.find((item) => item.countries.includes(selected.code))} {...frame} />;
  if (selected && layer === "themes" && links.data && search.theme) {
    const nameOf = (code: string) => links.data.countries.find((row) => row.code === code)?.name ?? code;
    detail = <ThemePanel name={selected.name} row={links.data.countries.find((row) => row.code === selected.code)} links={links.data.links} code={selected.code} theme={search.theme} codeName={nameOf} {...frame} />;
  }
  const tableOf = () => {
    if (layer === "events" && events.data) return <EventsTable data={events.data} onSelect={select} />;
    if (layer === "markets" && markets.data) return <MarketsTable data={markets.data} onSelect={select} />;
    if (layer !== "themes" || !links.data) return null;
    const { countries, notes } = links.data;
    const withheld = withLinks ? undefined : (notes ?? []).join(" ") || "The links between this theme's countries are part of the news section, which is not in your access.";
    return <ThemeTables data={links.data} onSelect={select} codeName={(code) => countries.find((row) => row.code === code)?.name ?? code} linksWithheld={withheld} />;
  };

  const period =
    layer === "events" ? (
      <Segmented label="Found in the last" value={range} onChange={(value) => set({ range: value === "7d" ? undefined : value })} options={RANGES} />
    ) : layer === "markets" ? (
      <Segmented label="Window" value={search.window ?? "5d"} onChange={(value) => set({ window: value === "5d" ? undefined : value })} options={WINDOWS} />
    ) : null;
  const rank = drawn?.rank;
  const side = choosing ? (
    <ThemeChoice onPick={(theme) => set({ theme, country: undefined })} />
  ) : detail ? (
    detail
  ) : rank ? (
    <div className="flex flex-col gap-gap">
      <Panel title={rank.title} hint={rank.hint}>
        {rank.rows.length > 0 ? <RankList label={rank.title} rows={rank.rows.slice(0, RANKED)} diverging={rank.diverging} onSelect={select} /> : <p className="m-0 text-data text-muted">Nothing to rank in this period. A longer one may have something.</p>}
        {rank.rows.length > RANKED && (
          <Button className="mt-4 w-full" onClick={() => set({ view: "table" })}>
            All {rank.rows.length} countries
          </Button>
        )}
      </Panel>
      {layer === "markets" && markets.data && markets.data.currencies.length > 0 && (
        <Panel title="Currencies" hint="Against the US dollar; the dollar itself is its index">
          <CurrencyBars rows={markets.data.currencies} />
        </Panel>
      )}
    </div>
  ) : current.error ? null : (
    <Panel title="Countries">
      <SkeletonRows rows={8} label="Loading the map" />
    </Panel>
  );
  const shown = drawn ?? BLANK;

  return (
    <IntelFrame page="map" lead="Where the news happens, how markets moved there, and how one theme ties countries together.">
      {!layer ? null : (
        <>
          <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
            <div className="flex min-w-0 flex-wrap items-end gap-x-4 gap-y-3">
              {layers.length > 1 && <Segmented label="Layer" value={layer} onChange={(value) => set({ layer: value === layers[0] ? undefined : value, country: undefined })} options={layers.map((value) => ({ value, label: LAYERS[value].label }))} />}
              {layer === "themes" && (
                <div className="w-80 max-w-full min-w-0">
                  <ThemePicker value={search.theme} onChange={(theme) => set({ theme, country: undefined })} />
                </div>
              )}
            </div>
            {!choosing && <Segmented label="View" value={search.view ?? "map"} onChange={(value) => set({ view: value === "table" ? "table" : undefined })} options={VIEWS} />}
          </div>
          <DelayNote until={drawn?.delayedUntil} />
          {current.error && <ErrorState explanation={explainError(current.error, "The map")} onRetry={() => void current.refetch()} />}
          <div className={cx("grid min-w-0 animate-rise-in items-start gap-gap", (!table || choosing || detail) && "lg:grid-cols-[minmax(0,1fr)_22rem]")}>
            {table && !choosing ? (
              <Panel title={LAYERS[layer].label} hint={LAYERS[layer].explains} actions={period} flush>
                {drawn ? tableOf() : !current.error && <SkeletonRows rows={8} label="Loading the table" />}
              </Panel>
            ) : (
              <Panel title={LAYERS[layer].label} hint={LAYERS[layer].explains} actions={period} flush>
                {/* Drawn before the data is here and kept between layers: colours arrive on a globe
                    that is already on screen, and a new layer keeps the place in view. */}
                <Globe fills={shown.fills} titles={shown.titles} labels={shown.labels} arcs={shown.arcs} frame={shown.frame} selected={selected?.numeric.padStart(3, "0")} onSelect={pickOnGlobe} label={shown.label} className="h-[23rem] sm:h-[clamp(24rem,calc(100dvh-24rem),46rem)]" />
                {shown.legend && <div className="border-t border-line px-pad py-item">{shown.legend}</div>}
              </Panel>
            )}
            {(!table || choosing || detail) && <div className="min-w-0">{side}</div>}
          </div>
          {drawn && (
            <div className="flex flex-col gap-1">
              {drawn.missing}
              <Notes notes={drawn.notes} />
            </div>
          )}
        </>
      )}
    </IntelFrame>
  );
}
