import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import type { ReactNode } from "react";
import { explainError } from "../api/errors";
import { mapEventsQuery, mapLinksQuery, mapMarketsQuery } from "../api/graph";
import type { CountryRef, MapEventsOut, MapLink, MapLinksOut, MapMarketsOut } from "../api/types";
import { PHONE, useMediaQuery } from "../lib/useMediaQuery";
import { MAP_LAYERS, type MapSearch } from "../router";
import { useMe } from "../shell/MeContext";
import { EmptyState, ErrorState, Panel, Segmented, SkeletonRows } from "../ui";
import { DelayNote, IntelFrame, Notes } from "./intel/IntelFrame";
import { countryShapes, drawableLinks, HEAT_STEPS, heatClass, joinByNumeric, moveBound, moveFill, signedPct, touchFill } from "./map/geo";
import { EventsPanel, EventsTable, HatchDefs, HeatLegend, MarketPanel, MarketsTable, MoveLegend, ThemePanel, ThemeTables, TouchLegend } from "./map/panels";
import { arcGroups, WorldMap } from "./map/WorldMap";
import { ThemePicker } from "./shared/ThemePicker";

// The world map (plan §9, M6): three layers, each only what the stored data supports. Event
// heat by the country an event happened in, the measured market move per country, and one
// theme's countries with its stored links between them. There is no layer of money moving:
// no such data is stored (docs/research/flow-sources-2026-12.md).

const route = getRouteApi("/map");
type Layer = (typeof MAP_LAYERS)[number];
const LAYER_LABEL: Record<Layer, string> = { events: "Event heat", markets: "Market move", themes: "Theme overlay" };
const LAYER_SECTION: Record<Layer, string> = { events: "news", markets: "performance", themes: "themes" };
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
  { value: "map", label: "Map" },
  { value: "table", label: "Table" },
] as const;
const HOURS = { "24h": 24, "7d": 168, "30d": 720, "90d": 2160 } as const;

/** Countries the map draws but the layer has nothing for, named (the hatch is not enough). */
function Missing({ title, names }: { title: string; names: readonly string[] }) {
  if (names.length === 0) return null;
  return (
    <details className="text-data text-muted">
      <summary className="cursor-pointer">
        {title} ({names.length})
      </summary>
      <p className="m-0 mt-1 max-w-measure">{names.join(", ")}.</p>
    </details>
  );
}

interface LayerView {
  fills: Map<string, string>;
  titles: Map<string, string>;
  legend: ReactNode;
  panel: ReactNode;
  table: ReactNode;
  missing: ReactNode;
  notes?: readonly string[];
  delayedUntil?: string | null;
  label: string;
  /** The links the map draws as lines (the theme overlay only). */
  links?: readonly MapLink[];
}

function eventsView(data: MapEventsOut, range: NonNullable<MapSearch["range"]>, selected: CountryRef | undefined, select: (code: string) => void): LayerView {
  const { joined, unplaced } = joinByNumeric(data.countries);
  const fills = new Map<string, string>();
  const titles = new Map<string, string>();
  for (const [numeric, row] of joined) {
    fills.set(numeric, HEAT_STEPS[heatClass(row.score, data.max_score)]!);
    titles.set(numeric, `${row.name}: ${row.events} events, heat ${row.score.toFixed(1)}`);
  }
  const empty = countryShapes()
    .filter((shape) => !shape.numeric || !joined.has(shape.numeric))
    .map((shape) => shape.name)
    .sort();
  const row = selected ? data.countries.find((country) => country.code === selected.code) : undefined;
  return {
    fills,
    titles,
    label: `World map of events by country, ${data.countries.length} countries with events. ${data.coverage.note}`,
    legend: <HeatLegend data={data} />,
    panel: selected ? <EventsPanel name={selected.name} row={row} code={selected.code} range={range} /> : null,
    table: <EventsTable data={data} onSelect={select} />,
    missing: (
      <>
        <Missing title="No event with a country located here in this window" names={empty} />
        <Missing title="Countries with events that this map has no shape for" names={unplaced.map((country) => `${country.name} (${country.events})`)} />
      </>
    ),
    notes: data.notes,
    delayedUntil: data.delayed_until,
  };
}

function marketsView(data: MapMarketsOut, selected: CountryRef | undefined, select: (code: string) => void): LayerView {
  const { joined } = joinByNumeric(data.countries);
  const bound = moveBound(data.countries.map((row) => row.return_pct));
  const fills = new Map<string, string>();
  const titles = new Map<string, string>();
  for (const [numeric, row] of joined) {
    if (row.return_pct !== null && row.return_pct !== undefined) fills.set(numeric, moveFill(row.return_pct, bound));
    titles.set(numeric, `${row.name}: ${row.return_pct === null || row.return_pct === undefined ? `no value (${row.missing})` : `${signedPct(row.return_pct)} (${row.reference.symbol})`}`);
  }
  const row = selected ? data.countries.find((country) => country.code === selected.code) : undefined;
  const currency = selected ? data.currencies.find((item) => item.countries.includes(selected.code)) : undefined;
  const without = data.countries.filter((country) => country.return_pct === null || country.return_pct === undefined).map((country) => `${country.name} (${country.missing})`);
  return {
    fills,
    titles,
    label: `World map of the market move over ${data.sessions} sessions, ${fills.size} countries measured`,
    legend: <MoveLegend bound={bound} sessions={data.sessions} />,
    panel: selected ? <MarketPanel name={selected.name} row={row} currency={currency} /> : null,
    table: <MarketsTable data={data} onSelect={select} />,
    missing: (
      <>
        <Missing title="Listed countries without a value" names={without} />
        <Missing title="Countries with recent events and no reference instrument" names={data.without_reference.map((country) => country.name)} />
        <p className="m-0 text-data text-muted">Every other country has no reference instrument and is hatched.</p>
      </>
    ),
    notes: data.notes,
  };
}

/** `withLinks` is false for a viewer without the news section: the server then sends no link
 * (a link names its event) and says so in `notes`; the screen says that, never "0 links". */
function themeView(data: MapLinksOut, theme: string, selected: CountryRef | undefined, select: (code: string) => void, withLinks: boolean): LayerView {
  const { joined, unplaced } = joinByNumeric(data.countries);
  // Lines are drawn between countries the map has a shape for; the rest are counted.
  const { drawn, undrawn } = drawableLinks(data.links, new Set([...joined.values()].map((row) => row.code)));
  const lines = arcGroups(drawn).length;
  const max = Math.max(0, ...data.countries.map((row) => row.located + row.mentioned));
  const fills = new Map<string, string>();
  const titles = new Map<string, string>();
  for (const [numeric, row] of joined) {
    fills.set(numeric, touchFill(row.located + row.mentioned, max));
    titles.set(numeric, `${row.name}: ${row.located} events there, ${row.mentioned} naming it`);
  }
  const byCode = new Map(data.countries.map((row) => [row.code, row]));
  const codeName = (code: string) => byCode.get(code)?.name ?? code;
  const row = selected ? byCode.get(selected.code) : undefined;
  return {
    fills,
    titles,
    label: withLinks
      ? `World map of the theme: ${joined.size} of its ${data.countries.length} countries drawn, and ${lines} ${lines === 1 ? "line" : "lines"} for ${drawn.length} of its ${data.links.length} links between them`
      : `World map of the theme: ${joined.size} of its ${data.countries.length} countries drawn; the links between them are not part of your access`,
    links: drawn,
    legend: <TouchLegend />,
    panel: selected ? <ThemePanel name={selected.name} row={row} links={data.links} code={selected.code} theme={theme} codeName={codeName} /> : null,
    table: <ThemeTables data={data} onSelect={select} codeName={codeName} linksWithheld={withLinks ? undefined : (data.notes ?? []).join(" ") || "The links between this theme's countries are part of the news section, which is not in your access."} />,
    missing: (
      <>
        <Missing title="Countries of this theme that this map has no shape for" names={unplaced.map((country) => `${country.name} (${country.located + country.mentioned})`)} />
        {undrawn > 0 && (
          <p className="m-0 text-data text-muted">
            {undrawn} of this theme&rsquo;s {data.links.length} links {undrawn === 1 ? "is" : "are"} not drawn: one end has no shape on this map, or both ends are the same country. The table lists every link.
          </p>
        )}
        <Missing title="Codes the theme names that are no country on the map" names={(data.unmapped ?? []).map((item) => `${item.code}: ${item.why} (${item.events})`)} />
      </>
    ),
    notes: data.notes,
    delayedUntil: data.delayed_until,
  };
}

export default function MapPage() {
  const me = useMe();
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const phone = useMediaQuery(PHONE);
  const set = (patch: Partial<MapSearch>) => void navigate({ search: (previous) => ({ ...previous, ...patch }), replace: true });
  const layers = MAP_LAYERS.filter((layer) => me.sections.includes(LAYER_SECTION[layer]));
  const layer: Layer | undefined = search.layer && layers.includes(search.layer) ? search.layer : layers[0];
  const range = search.range ?? "7d";
  const events = useQuery({ ...mapEventsQuery({ hours: HOURS[range] }), enabled: layer === "events" });
  const markets = useQuery({ ...mapMarketsQuery(search.window ?? "5d"), enabled: layer === "markets" });
  const links = useQuery({ ...mapLinksQuery(search.theme ?? ""), enabled: layer === "themes" && Boolean(search.theme) });
  const current = layer === "events" ? events : layer === "markets" ? markets : links;

  // Every layer's data names its countries; the selection is by ISO alpha-2 in the address.
  const known: CountryRef[] = [...(events.data?.countries ?? []), ...(markets.data?.countries ?? []), ...(links.data?.countries ?? [])];
  const selected: CountryRef | undefined = search.country
    ? (known.find((country) => country.code === search.country) ?? { code: search.country, iso3: "", numeric: "", name: search.country })
    : undefined;
  const select = (code: string | undefined) => set({ country: code });
  const selectNumeric = (numeric: string | undefined) => {
    if (!numeric) return select(undefined);
    const found = known.find((country) => country.numeric === numeric);
    if (found) select(found.code);
    else set({ country: undefined });
  };
  const numericOf = (code: string) => known.find((country) => country.code === code)?.numeric;
  const nameOf = (code: string) => known.find((country) => country.code === code)?.name ?? code;

  const view: LayerView | null =
    layer === "events" && events.data
      ? eventsView(events.data, range, selected, select)
      : layer === "markets" && markets.data
        ? marketsView(markets.data, selected, select)
        : layer === "themes" && links.data && search.theme
          ? themeView(links.data, search.theme, selected, select, me.sections.includes("news"))
          : null;
  const selectedNumeric = selected?.numeric || undefined;

  return (
    <IntelFrame page="map" lead="Where the stored data says things are happening: events by the country they happened in, the measured market move per country, and one theme's countries with the links between them.">
      <HatchDefs />
      {!layer ? null : (
        <>
          <div className="flex flex-wrap items-end gap-x-4 gap-y-2">
            {layers.length > 1 && <Segmented label="Layer" value={layer} onChange={(value) => set({ layer: value === layers[0] ? undefined : value, country: undefined })} options={layers.map((value) => ({ value, label: LAYER_LABEL[value] }))} />}
            {layer === "events" && <Segmented label="Found in the last" value={range} onChange={(value) => set({ range: value === "7d" ? undefined : value })} options={RANGES} />}
            {layer === "markets" && <Segmented label="Window" value={search.window ?? "5d"} onChange={(value) => set({ window: value === "5d" ? undefined : value })} options={WINDOWS} />}
            {layer === "themes" && (
              <div className="min-w-0 sm:w-72">
                <ThemePicker value={search.theme} onChange={(theme) => set({ theme, country: undefined })} />
              </div>
            )}
            {!phone && <Segmented label="View" value={search.view ?? "map"} onChange={(value) => set({ view: value === "table" ? "table" : undefined })} options={VIEWS} />}
          </div>
          {layer === "themes" && !search.theme && (
            <EmptyState icon="intelligence" title="Choose a theme">
              Its countries light up and its stored links between them are drawn as lines.
            </EmptyState>
          )}
          {current.isPending && (layer !== "themes" || search.theme) && <SkeletonRows rows={6} label="Loading the map" />}
          {current.error && <ErrorState explanation={explainError(current.error, "The map")} onRetry={() => void current.refetch()} />}
          {view && (
            <>
              <DelayNote until={view.delayedUntil} />
              <div className="grid min-w-0 gap-gap lg:grid-cols-[minmax(0,1fr)_22rem] lg:items-start">
                <div className="flex min-w-0 flex-col gap-gap">
                  {search.view === "table" && !phone ? (
                    <Panel title={`${LAYER_LABEL[layer]}, as a table`} flush>
                      {view.table}
                    </Panel>
                  ) : (
                    <div className="flex min-w-0 flex-col gap-2 rounded-panel border border-line bg-surface p-2">
                      <WorldMap fills={view.fills} titles={view.titles} selected={selectedNumeric} onSelect={selectNumeric} links={view.links} numericOf={numericOf} nameOf={nameOf} missing={layer === "themes" ? "neutral" : "hatch"} label={view.label} />
                      {view.legend}
                    </div>
                  )}
                  {view.missing}
                  <Notes notes={view.notes} />
                </div>
                {view.panel ?? (
                  <p className="m-0 rounded-panel border border-line bg-surface p-pad text-data text-muted">
                    {selected ? `${selected.name}: nothing in this layer.` : `Click a country${phone ? " (tap on a phone)" : ""} to see what is behind its colour, or use the table.`}
                  </p>
                )}
              </div>
              {phone && (
                <Panel title={`${LAYER_LABEL[layer]}, as a list`} flush>
                  {view.table}
                </Panel>
              )}
            </>
          )}
        </>
      )}
    </IntelFrame>
  );
}
