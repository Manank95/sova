import { Link } from "@tanstack/react-router";
import { Fragment } from "react";
import type { MapCountryEvents, MapCountryMarket, MapCountryTouch, MapCurrencyMove, MapEventsOut, MapLink, MapLinksOut, MapMarketsOut } from "../../api/types";
import { formatDate, formatShortStamp } from "../../lib/format";
import type { MapSearch } from "../../router";
import { useChainParam } from "../../shell/audit/chainRef";
import { useMe } from "../../shell/MeContext";
import { DataTable, InjectionFlag, Untrusted, type Column } from "../../ui";
import { HEAT_STEPS, heatLabels, moveLegend, NEUTRAL, NO_DATA, signedPct, TOUCH_STEPS } from "./geo";

// The map's legends, its side panel per layer and the table view of each layer.

const LINK = "text-accent underline underline-offset-2";
/** The map's window as the news page's range, where the news page has that range (it has no
 * 90 days: the link then says nothing about a range). */
const NEWS_RANGE: Record<NonNullable<MapSearch["range"]>, "24h" | "7d" | "30d" | undefined> = { "24h": "24h", "7d": "7d", "30d": "30d", "90d": undefined };

function Swatch({ fill, label }: { fill: string; label: string }) {
  return (
    <span className="inline-flex items-center gap-1">
      <svg width="14" height="14" aria-hidden="true" className="shrink-0">
        <rect width="14" height="14" style={{ fill, stroke: "var(--sv-line)", strokeWidth: 1 }} />
      </svg>
      {label}
    </span>
  );
}

export function HatchDefs() {
  return (
    <svg width="0" height="0" aria-hidden="true" className="absolute">
      <defs>
        <pattern id="map-hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
          <rect width="6" height="6" style={{ fill: "var(--sv-surface)" }} />
          <line x1="0" y1="0" x2="0" y2="6" style={{ stroke: "var(--sv-line)", strokeWidth: 2 }} />
        </pattern>
      </defs>
    </svg>
  );
}

// ------------------------------------------------------------------------- legends
export function HeatLegend({ data }: { data: MapEventsOut }) {
  const labels = heatLabels(data.max_score);
  return (
    <div role="group" aria-label="Legend" className="flex flex-col gap-1 text-data text-muted">
      <p className="m-0 flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="font-semibold text-text">Heat: the sum of triage importance of the events located there</span>
        {labels.map((label, index) => (
          <Swatch key={label} fill={HEAT_STEPS[index]!} label={label} />
        ))}
        {/* No heat anywhere: events may still be located (none triaged yet), in the first step. */}
        {labels.length === 0 && data.countries.length > 0 && <Swatch fill={HEAT_STEPS[0]!} label="events located there, none triaged yet" />}
        <Swatch fill={NO_DATA} label="no event located there" />
      </p>
      <p role="note" className="m-0 font-semibold text-text">
        {data.coverage.note}
      </p>
      <p className="m-0">
        Events from {formatShortStamp(data.since)} to {formatShortStamp(data.until)}, folded copies counted once. The country is where an event happened, as the feed or the entity linker recorded it.
      </p>
    </div>
  );
}

export function MoveLegend({ bound, sessions }: { bound: number; sessions: number }) {
  return (
    <div role="group" aria-label="Legend" className="flex flex-col gap-1 text-data text-muted">
      <p className="m-0 flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="font-semibold text-text">
          Change over {sessions} {sessions === 1 ? "session" : "sessions"}
        </span>
        {moveLegend(bound).map(({ fill, label }, index) => (
          <Fragment key={fill}>
            {index === 3 && <Swatch fill={NEUTRAL} label="0" />}
            <Swatch fill={fill} label={label} />
          </Fragment>
        ))}
        <Swatch fill={NO_DATA} label="no reference instrument, or no stored bars" />
      </p>
      <p className="m-0">Measured from stored daily closes only; each value is dated by its last bar. A US-listed country fund moves with the currency as well as the market.</p>
    </div>
  );
}

export function TouchLegend() {
  return (
    <div role="group" aria-label="Legend" className="flex flex-col gap-1 text-data text-muted">
      <p className="m-0 flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="font-semibold text-text">The theme&rsquo;s countries</span>
        {TOUCH_STEPS.map((fill, index) => (
          <Swatch key={fill} fill={fill} label={["few of its events", "more", "most"][index]!} />
        ))}
        <span className="inline-flex items-center gap-1">
          <svg width="22" height="6" aria-hidden="true">
            <line x1="0" y1="3" x2="22" y2="3" style={{ stroke: "var(--sv-text)", strokeWidth: 2 }} />
          </svg>
          computed link
        </span>
        <span className="inline-flex items-center gap-1">
          <svg width="22" height="6" aria-hidden="true">
            <line x1="0" y1="3" x2="22" y2="3" style={{ stroke: "var(--sv-text)", strokeWidth: 2, strokeDasharray: "5 4" }} />
          </svg>
          inferred link
        </span>
      </p>
      <p className="m-0">A line joins two countries when a stored link connects them through one of this theme&rsquo;s events or the research done on it. It shows influence as a model or code read it, not money moving.</p>
    </div>
  );
}

// -------------------------------------------------------------------- side panels
function PanelFrame({ name, children }: { name: string; children: React.ReactNode }) {
  return (
    <section aria-label="Selected country" className="flex min-w-0 flex-col gap-2 rounded-panel border border-line bg-surface p-pad">
      <h2 className="m-0 text-ui font-semibold">{name}</h2>
      {children}
    </section>
  );
}

/** `range` is the window the heat was counted over; the link to the news carries it and
 * nothing else the heat did not use (no theme: the heat is of every event). */
export function EventsPanel({ name, row, code, range }: { name: string; row: MapCountryEvents | undefined; code: string | undefined; range: NonNullable<MapSearch["range"]> }) {
  const chain = useChainParam();
  return (
    <PanelFrame name={name}>
      {!row ? (
        <p className="m-0 text-data text-muted">No event in this window was located here.</p>
      ) : (
        <>
          <p className="m-0 font-data text-data">
            {row.events.toLocaleString()} events, {row.triaged.toLocaleString()} triaged, heat {row.score.toFixed(2)}, {(row.share * 100).toFixed(1)} % of the events with a country
          </p>
          <h3 className="m-0 text-ui font-semibold">Most important</h3>
          <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
            {row.top.map((event) => (
              <li key={event.id} className="flex flex-col items-start gap-0.5">
                <button type="button" onClick={() => chain.open("event", event.id)} className="text-left text-ui text-accent underline-offset-2 hover:underline [overflow-wrap:anywhere]">
                  <Untrusted>{event.title}</Untrusted>
                </button>
                {event.needs_human_review && <InjectionFlag />}
                <span className="font-data text-data text-muted">
                  {event.importance === null || event.importance === undefined ? "untriaged" : `importance ${event.importance.toFixed(2)}`}
                  {event.discovered_at && `, found ${formatShortStamp(event.discovered_at)}`}
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
      {code && (
        <Link to="/news" search={{ country: code, range: NEWS_RANGE[range] }} className={LINK}>
          News from {name}
        </Link>
      )}
    </PanelFrame>
  );
}

export function MarketPanel({ name, row, currency }: { name: string; row: MapCountryMarket | undefined; currency: MapCurrencyMove | undefined }) {
  const me = useMe();
  return (
    <PanelFrame name={name}>
      {!row ? (
        <p className="m-0 text-data text-muted">No reference instrument is set for {name}.</p>
      ) : (
        <>
          <p className="m-0 text-data">
            {row.reference.symbol ? (
              <>
                <span className="font-data font-semibold">{row.reference.symbol}</span>
                {row.reference.name && ` ${row.reference.name}`}
              </>
            ) : (
              "No reference instrument"
            )}
          </p>
          <p className="m-0 text-data text-muted">{row.reference.source}</p>
          {row.return_pct !== null && row.return_pct !== undefined ? (
            <p className="m-0 font-data text-ui">
              <span className={row.return_pct >= 0 ? "text-gain" : "text-loss"}>{signedPct(row.return_pct)}</span> over {row.sessions} {row.sessions === 1 ? "session" : "sessions"}, in {row.reference.basis}
            </p>
          ) : (
            <p className="m-0 text-data">No value: {row.missing}.</p>
          )}
          {row.as_of && (
            <p className="m-0 font-data text-data text-muted">
              last bar {formatDate(row.as_of)}
              {row.from_bar && `, from ${formatDate(row.from_bar)}`}
              {row.stale && ", older than five days"}
            </p>
          )}
          {row.reference.symbol && row.return_pct !== null && row.return_pct !== undefined && me.sections.includes("positions") && (
            <Link to="/instruments/$symbol" params={{ symbol: row.reference.symbol }} search={{}} className={LINK}>
              Open {row.reference.symbol}
            </Link>
          )}
        </>
      )}
      {currency && (
        <p className="m-0 text-data">
          {currency.name}: {currency.return_pct === null || currency.return_pct === undefined ? `no value (${currency.missing})` : currencyMove(currency)}
          <span className="block text-muted">{currency.note}</span>
        </p>
      )}
    </PanelFrame>
  );
}

export function ThemePanel({ name, row, links, code, theme, codeName }: { name: string; row: MapCountryTouch | undefined; links: readonly MapLink[]; code: string | undefined; theme: string; codeName: (code: string) => string }) {
  const me = useMe();
  const mine = code ? links.filter((link) => link.source === code || link.target === code) : [];
  return (
    <PanelFrame name={name}>
      {!row ? (
        <p className="m-0 text-data text-muted">None of this theme&rsquo;s events happened in or names {name}.</p>
      ) : (
        <p className="m-0 font-data text-data">
          {row.located} of its events happened here; {row.mentioned} name it
        </p>
      )}
      {mine.length > 0 && (
        <>
          <h3 className="m-0 text-ui font-semibold">Links</h3>
          <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
            {mine.map((link) => (
              <li key={link.id} data-link={link.kind} className="flex flex-col gap-0.5 border-l-2 border-line pl-2 text-data">
                <span>
                  {codeName(link.source)} {link.relation.replace(/_/g, " ")} {codeName(link.target)}
                  <span className="text-muted"> · {link.kind === "inferred" ? "inferred by a model" : "computed by code"}</span>
                </span>
                {link.rationale && (
                  <span className="[overflow-wrap:anywhere]">
                    <Untrusted>{link.rationale}</Untrusted>
                  </span>
                )}
                {link.rationale && link.flagged && <InjectionFlag className="self-start" />}
              </li>
            ))}
          </ul>
        </>
      )}
      {code && me.sections.includes("news") && (
        <Link to="/news" search={{ country: code, theme }} className={LINK}>
          This theme&rsquo;s news from {name}
        </Link>
      )}
    </PanelFrame>
  );
}

// -------------------------------------------------------------------------- tables
export function EventsTable({ data, onSelect }: { data: MapEventsOut; onSelect: (code: string) => void }) {
  const columns: Column<MapCountryEvents>[] = [
    { id: "name", header: "Country", cell: (row) => row.name, sortValue: (row) => row.name, primary: true },
    { id: "events", header: "Events", cell: (row) => row.events.toLocaleString(), sortValue: (row) => row.events, align: "right", primary: true },
    { id: "triaged", header: "Triaged", cell: (row) => row.triaged.toLocaleString(), sortValue: (row) => row.triaged, align: "right" },
    { id: "score", header: "Heat", cell: (row) => row.score.toFixed(2), sortValue: (row) => row.score, align: "right", primary: true },
    { id: "share", header: "Share", cell: (row) => `${(row.share * 100).toFixed(1)} %`, sortValue: (row) => row.share, align: "right" },
  ];
  return <DataTable label="Events by country" columns={columns} rows={data.countries} rowKey={(row) => row.code} onRowClick={(row) => onSelect(row.code)} rowActionLabel="Show in the panel" />;
}

/** A currency against the dollar; the dollar itself is its index ("DX-Y.NYB +0.88 %"). */
function currencyMove(row: MapCurrencyMove): string {
  if (row.return_pct === null || row.return_pct === undefined) return "";
  return row.currency === "USD" ? `dollar index (${row.symbol}) ${signedPct(row.return_pct)}` : `${signedPct(row.return_pct)} against the dollar`;
}

export function MarketsTable({ data, onSelect }: { data: MapMarketsOut; onSelect: (code: string) => void }) {
  const columns: Column<MapCountryMarket>[] = [
    { id: "name", header: "Country", cell: (row) => row.name, sortValue: (row) => row.name, primary: true },
    { id: "symbol", header: "Reference", cell: (row) => row.reference.symbol || "none", sortValue: (row) => row.reference.symbol },
    { id: "return", header: "Change", cell: (row) => (row.return_pct === null || row.return_pct === undefined ? <span className="text-muted">{row.missing}</span> : signedPct(row.return_pct)), sortValue: (row) => row.return_pct ?? undefined, align: "right", primary: true },
    { id: "asof", header: "Last bar", cell: (row) => (row.as_of ? formatDate(row.as_of) : ""), sortValue: (row) => row.as_of ?? undefined },
    { id: "basis", header: "In", cell: (row) => row.reference.basis, sortValue: (row) => row.reference.basis },
  ];
  const currencyColumns: Column<MapCurrencyMove>[] = [
    { id: "currency", header: "Currency", cell: (row) => `${row.name} (${row.currency})`, primary: true },
    { id: "symbol", header: "Pair", cell: (row) => row.symbol },
    {
      id: "return",
      header: "Change",
      cell: (row) => (row.return_pct === null || row.return_pct === undefined ? <span className="text-muted">{row.missing}</span> : row.currency === "USD" ? `${signedPct(row.return_pct)} (index)` : `${signedPct(row.return_pct)} vs USD`),
      sortValue: (row) => row.return_pct ?? undefined,
      align: "right",
      primary: true,
    },
    { id: "asof", header: "Last bar", cell: (row) => (row.as_of ? formatDate(row.as_of) : "") },
  ];
  return (
    <div className="flex flex-col gap-gap">
      <DataTable label="Market move by country" columns={columns} rows={data.countries} rowKey={(row) => row.code} onRowClick={(row) => onSelect(row.code)} rowActionLabel="Show in the panel" />
      <DataTable label="Currencies against the dollar" columns={currencyColumns} rows={data.currencies} rowKey={(row) => row.currency} />
    </div>
  );
}

/** `linksWithheld`: the server's note for a viewer it sends no links to (they belong to the
 * news section); shown in place of the links table, which would read as "none exist". */
export function ThemeTables({ data, onSelect, codeName, linksWithheld }: { data: MapLinksOut; onSelect: (code: string) => void; codeName: (code: string) => string; linksWithheld?: string }) {
  const columns: Column<MapCountryTouch>[] = [
    { id: "name", header: "Country", cell: (row) => row.name, sortValue: (row) => row.name, primary: true },
    { id: "located", header: "Events there", cell: (row) => row.located, sortValue: (row) => row.located, align: "right", primary: true },
    { id: "mentioned", header: "Events naming it", cell: (row) => row.mentioned, sortValue: (row) => row.mentioned, align: "right" },
  ];
  const linkColumns: Column<MapLink>[] = [
    { id: "source", header: "From", cell: (link) => codeName(link.source), primary: true },
    { id: "relation", header: "Relation", cell: (link) => link.relation.replace(/_/g, " "), primary: true },
    { id: "target", header: "To", cell: (link) => codeName(link.target), primary: true },
    { id: "kind", header: "Made by", cell: (link) => (link.kind === "inferred" ? "inferred by a model" : "computed by code"), sortValue: (link) => link.kind },
    { id: "rationale", header: "Rationale", cell: (link) => (
        <span className="flex flex-col items-start gap-0.5">
          <Untrusted className="[overflow-wrap:anywhere]">{link.rationale}</Untrusted>
          {link.rationale && link.flagged && <InjectionFlag />}
        </span>
      ),
      width: "min-w-64",
    },
  ];
  return (
    <div className="flex flex-col gap-gap">
      <DataTable label="The theme's countries" columns={columns} rows={data.countries} rowKey={(row) => row.code} onRowClick={(row) => onSelect(row.code)} rowActionLabel="Show in the panel" />
      {linksWithheld !== undefined ? (
        <p data-links-withheld className="m-0 text-data text-muted">
          {linksWithheld}
        </p>
      ) : (
      <DataTable label="Links between the theme's countries" columns={linkColumns} rows={data.links} rowKey={(link) => link.id} empty={<p className="m-0 p-pad text-data text-muted">No stored link joins two of this theme&rsquo;s countries.</p>} />
      )}
    </div>
  );
}
