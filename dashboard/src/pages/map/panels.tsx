import { Link } from "@tanstack/react-router";
import type { ReactNode, Ref } from "react";
import type { MapCountryEvents, MapCountryMarket, MapCountryTouch, MapCurrencyMove, MapEventsOut, MapLink, MapLinksOut, MapMarketsOut } from "../../api/types";
import { formatDate, formatShortStamp } from "../../lib/format";
import type { MapSearch } from "../../router";
import { useChainParam } from "../../shell/audit/chainRef";
import { useMe } from "../../shell/MeContext";
import { BarList, cx, DataTable, Disclosure, Help, IconButton, InjectionFlag, Untrusted, type Column } from "../../ui";
import { HEAT_STEPS, heatLabels, moveLegend, NEUTRAL, NO_DATA, signedPct, TOUCH_STEPS } from "./geo";

// The map's legends, its ranking, its side panel per layer and the table view of each layer.

const LINK = "self-start text-ui text-accent underline underline-offset-4";
/** The map's window as the news page's range, where the news page has that range (it has no
 * 90 days: the link then says nothing about a range). */
const NEWS_RANGE: Record<NonNullable<MapSearch["range"]>, "24h" | "7d" | "30d" | undefined> = { "24h": "24h", "7d": "7d", "30d": "30d", "90d": undefined };

// ------------------------------------------------------------------------- legends
function Swatch({ fill, label }: { fill: string; label: string }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <span aria-hidden="true" className="h-2.5 w-4 shrink-0" style={{ background: fill }} />
      {label}
    </span>
  );
}

/** The steps of a scale side by side, with what its two ends mean in words. */
function Scale({ from, to, fills }: { from: string; to: string; fills: readonly string[] }) {
  return (
    <span className="inline-flex items-center gap-2">
      {from}
      <span aria-hidden="true" className="inline-flex h-2.5 shrink-0">
        {fills.map((fill) => (
          <span key={fill} className="h-full w-6" style={{ background: fill }} />
        ))}
      </span>
      {to}
    </span>
  );
}

/** What each step of a scale stands for, behind the legend's "?". */
function Steps({ items }: { items: readonly { fill: string; label: string }[] }) {
  return (
    <span className="mt-2 flex flex-col gap-1 font-data">
      {items.map(({ fill, label }) => (
        <Swatch key={label} fill={fill} label={label} />
      ))}
    </span>
  );
}

const LEGEND = "flex flex-wrap items-center gap-x-5 gap-y-1.5 text-data text-muted";

export function HeatLegend({ data }: { data: MapEventsOut }) {
  const labels = heatLabels(data.max_score);
  return (
    <div role="group" aria-label="Legend" className={LEGEND}>
      {labels.length > 0 && <Scale from="Quiet" to="Most important news" fills={HEAT_STEPS} />}
      {/* No heat anywhere: events may still be placed (none scored yet), in the first step. */}
      {labels.length === 0 && data.countries.length > 0 && <Swatch fill={HEAT_STEPS[0]!} label="News there, not scored yet" />}
      <Swatch fill={NO_DATA} label="No news placed here" />
      <span className="inline-flex items-center">
        How heat is counted
        <Help about="heat">
          Heat adds up how important each story from a country is, so a few big stories can outweigh many small ones. Copies of one story count once. The country is where the story happened, as the feed or the entity linker recorded it.
          <span className="mt-2 block text-muted">
            Stories found from {formatShortStamp(data.since)} to {formatShortStamp(data.until)}.
          </span>
          {labels.length > 0 && <Steps items={labels.map((label, index) => ({ fill: HEAT_STEPS[index]!, label }))} />}
        </Help>
      </span>
    </div>
  );
}

export function MoveLegend({ bound, sessions }: { bound: number; sessions: number }) {
  const steps = moveLegend(bound);
  return (
    <div role="group" aria-label="Legend" className={LEGEND}>
      <Scale from={`\u25BC Fell up to ${bound}%`} to={`\u25B2 Rose up to ${bound}%`} fills={[...steps.slice(0, 3).map((step) => step.fill), NEUTRAL, ...steps.slice(3).map((step) => step.fill)]} />
      <Swatch fill={NO_DATA} label="No price stored" />
      <span className="inline-flex items-center">
        How the move is measured
        <Help about="the market move">
          The change over {sessions} {sessions === 1 ? "session" : "sessions"} of one fund or index per country, from stored daily closes only. A country fund listed in the US moves with the currency as well as the market.
          <Steps items={[...steps.slice(0, 3), { fill: NEUTRAL, label: "0%" }, ...steps.slice(3)]} />
        </Help>
      </span>
    </div>
  );
}

function LineKey({ dashed = false, label }: { dashed?: boolean; label: string }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <svg width="26" height="6" viewBox="0 0 26 6" aria-hidden="true">
        {dashed ? <path d="M0 2.5h7v1H0zM10 2h7v2h-7zM20 1.2h6v3.6h-6z" fill="currentColor" /> : <path d="M0 2.6 26 .8v4.4L0 3.4z" fill="currentColor" />}
      </svg>
      {label}
    </span>
  );
}

/** `links` is false for a viewer the server sends no links to: no line is explained then. */
export function TouchLegend({ links }: { links: boolean }) {
  return (
    <div role="group" aria-label="Legend" className={LEGEND}>
      <Scale from="Few of its stories" to="Most" fills={TOUCH_STEPS} />
      {links && (
        <>
          <LineKey label="Link found by code" />
          <LineKey dashed label="Link a model inferred" />
          <span className="inline-flex items-center">
            Lines thicken toward the country affected. This is influence, not money moving.
            <Help about="a link">
              A line joins two countries when a stored link connects them through one of this theme&rsquo;s stories or the research done on it. The dots travel the same way as the line thickens; a line that is even all along points both ways. A thicker line holds more links.
            </Help>
          </span>
        </>
      )}
    </div>
  );
}

// ------------------------------------------------------------------------- ranking
export interface RankRow {
  code: string;
  name: string;
  value: number;
  figure: ReactNode;
  note?: string;
}

/** The countries in order, as buttons: the globe's data for the keyboard. */
export function RankList({ label, rows, diverging, onSelect }: { label: string; rows: readonly RankRow[]; diverging?: boolean; onSelect: (code: string) => void }) {
  return (
    <BarList
      label={label}
      diverging={diverging}
      items={rows.map((row) => ({
        key: row.code,
        value: row.value,
        figure: row.figure,
        label: (
          <button type="button" data-rank={row.code} onClick={() => onSelect(row.code)} className="inline-flex max-w-full items-baseline gap-2 text-left underline-offset-4 hover:underline">
            <span className="truncate font-semibold">{row.name}</span>
            {row.note && <span className="shrink-0 text-muted">{row.note}</span>}
          </button>
        ),
      }))}
    />
  );
}

export function CurrencyBars({ rows }: { rows: readonly MapCurrencyMove[] }) {
  return (
    <BarList
      label="Currency moves"
      diverging
      items={rows.map((row) => ({ key: row.currency, label: row.name, value: row.return_pct ?? 0, figure: row.return_pct === null || row.return_pct === undefined ? <span className="text-muted">no value</span> : signedPct(row.return_pct) }))}
    />
  );
}

// -------------------------------------------------------------------- side panels
export interface PanelFrameProps {
  /** The heading: focus goes here when a country is chosen. */
  headingRef: Ref<HTMLHeadingElement>;
  onClose: () => void;
}

function PanelFrame({ name, headingRef, onClose, children }: PanelFrameProps & { name: string; children: ReactNode }) {
  return (
    <section aria-label="Selected country" className="flex min-w-0 flex-col gap-4 rounded-panel border border-line bg-surface p-pad">
      <div className="flex items-start justify-between gap-2">
        <h2 ref={headingRef} tabIndex={-1} className="m-0 text-body font-semibold outline-offset-4">
          {name}
        </h2>
        <IconButton icon="close" label="Back to the ranking" onClick={onClose} className="-mt-2 -mr-2" />
      </div>
      {children}
    </section>
  );
}

function Facts({ items }: { items: readonly { label: string; value: ReactNode }[] }) {
  return (
    <dl className="m-0 grid grid-cols-2 gap-x-4 gap-y-3">
      {items.map(({ label, value }) => (
        <div key={label} className="min-w-0">
          <dt className="text-data text-muted">{label}</dt>
          <dd className="m-0 mt-0.5 font-data text-body font-semibold">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

/** `range` is the window the heat was counted over; the link to the news carries it and
 * nothing else the heat did not use (no theme: the heat is of every event). */
export function EventsPanel({ name, row, code, range, ...frame }: PanelFrameProps & { name: string; row: MapCountryEvents | undefined; code: string; range: NonNullable<MapSearch["range"]> }) {
  const chain = useChainParam();
  return (
    <PanelFrame name={name} {...frame}>
      {!row ? (
        <p className="m-0 text-data text-muted">No story in this period was placed here.</p>
      ) : (
        <>
          <Facts
            items={[
              { label: "Stories", value: row.events.toLocaleString() },
              { label: "Scored so far", value: row.triaged.toLocaleString() },
              { label: "Heat", value: row.score.toFixed(1) },
              { label: "Share of placed news", value: `${(row.share * 100).toFixed(1)}%` },
            ]}
          />
          {row.top.length > 0 && (
            <div>
              <h3 className="m-0 text-data font-normal text-muted">Most important stories</h3>
              <ul className="m-0 mt-1 flex list-none flex-col divide-y divide-line p-0">
                {row.top.map((event) => (
                  <li key={event.id} className="flex flex-col items-start gap-1 py-item">
                    <button type="button" onClick={() => chain.open("event", event.id)} className="text-left text-ui underline-offset-4 hover:underline [overflow-wrap:anywhere]">
                      <Untrusted>{event.title}</Untrusted>
                    </button>
                    {event.needs_human_review && <InjectionFlag />}
                    <span className="text-data text-muted">
                      {event.importance === null || event.importance === undefined ? "Not scored yet" : `Importance ${Math.round(event.importance * 100)}`}
                      {event.discovered_at && `, found ${formatShortStamp(event.discovered_at)}`}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </>
      )}
      <Link to="/news" search={{ country: code, range: NEWS_RANGE[range] }} className={LINK}>
        News from {name}
      </Link>
    </PanelFrame>
  );
}

export function MarketPanel({ name, row, currency, ...frame }: PanelFrameProps & { name: string; row: MapCountryMarket | undefined; currency: MapCurrencyMove | undefined }) {
  const me = useMe();
  const measured = row && row.return_pct !== null && row.return_pct !== undefined;
  return (
    <PanelFrame name={name} {...frame}>
      {!row ? (
        <p className="m-0 text-data text-muted">No fund or index is set for {name}.</p>
      ) : (
        <>
          {measured ? (
            <div>
              <p className={cx("m-0 font-data text-figure font-semibold", row.return_pct! >= 0 ? "text-gain" : "text-loss")}>{signedPct(row.return_pct)}</p>
              <p className="m-0 mt-1 text-data text-muted">
                over {row.sessions} {row.sessions === 1 ? "session" : "sessions"}, in {row.reference.basis}
              </p>
            </div>
          ) : (
            <p className="m-0 text-ui">No value: {row.missing}.</p>
          )}
          <div className="text-data">
            <p className="m-0">
              {row.reference.symbol ? (
                <>
                  <span className="font-data font-semibold">{row.reference.symbol}</span>
                  {row.reference.name && ` ${row.reference.name}`}
                </>
              ) : (
                "No fund or index set"
              )}
            </p>
            <p className="m-0 mt-0.5 text-muted">Chosen from {row.reference.source}</p>
            {row.as_of && (
              <p className="m-0 mt-0.5 text-muted">
                {row.from_bar ? `${formatDate(row.from_bar)} to ${formatDate(row.as_of)}` : `Last close ${formatDate(row.as_of)}`}
                {row.stale && ", older than five days"}
              </p>
            )}
          </div>
          {row.reference.symbol && measured && me.sections.includes("positions") && (
            <Link to="/instruments/$symbol" params={{ symbol: row.reference.symbol }} search={{}} className={LINK}>
              Open {row.reference.symbol}
            </Link>
          )}
        </>
      )}
      {currency && (
        <p className="m-0 border-t border-line pt-3 text-data">
          {currency.name}: {currency.return_pct === null || currency.return_pct === undefined ? `no value (${currency.missing})` : currencyMove(currency)}
          <span className="block text-muted">{currency.note}</span>
        </p>
      )}
    </PanelFrame>
  );
}

const LINKS_SHOWN = 5;

export function ThemePanel({ name, row, links, code, theme, codeName, ...frame }: PanelFrameProps & { name: string; row: MapCountryTouch | undefined; links: readonly MapLink[]; code: string; theme: string; codeName: (code: string) => string }) {
  const me = useMe();
  const mine = links.filter((link) => link.source === code || link.target === code);
  const item = (link: MapLink) => (
    <li key={link.id} data-link={link.kind} className="flex flex-col gap-1 py-item text-data">
      <span className="font-semibold">
        {codeName(link.source)} {link.relation.replace(/_/g, " ")} {codeName(link.target)}
      </span>
      {link.rationale && (
        <span className="[overflow-wrap:anywhere]">
          <Untrusted>{link.rationale}</Untrusted>
        </span>
      )}
      {link.rationale && link.flagged && <InjectionFlag className="self-start" />}
      <span className="text-muted">{link.kind === "inferred" ? "Inferred by a model" : "Found by code"}</span>
    </li>
  );
  const LIST = "m-0 flex list-none flex-col divide-y divide-line p-0";
  return (
    <PanelFrame name={name} {...frame}>
      {!row ? (
        <p className="m-0 text-data text-muted">None of this theme&rsquo;s stories happened in or name {name}.</p>
      ) : (
        <Facts
          items={[
            { label: "Stories from here", value: row.located },
            { label: "Stories that name it", value: row.mentioned },
          ]}
        />
      )}
      {mine.length > 0 && (
        <div>
          <h3 className="m-0 text-data font-normal text-muted">Links with other countries</h3>
          <ul className={LIST}>{mine.slice(0, LINKS_SHOWN).map(item)}</ul>
          {mine.length > LINKS_SHOWN && (
            <Disclosure summary={`${mine.length - LINKS_SHOWN} more links`}>
              <ul className={LIST}>{mine.slice(LINKS_SHOWN).map(item)}</ul>
            </Disclosure>
          )}
        </div>
      )}
      {me.sections.includes("news") && (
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
    { id: "events", header: "Stories", cell: (row) => row.events.toLocaleString(), sortValue: (row) => row.events, align: "right", primary: true },
    { id: "triaged", header: "Scored", cell: (row) => row.triaged.toLocaleString(), sortValue: (row) => row.triaged, align: "right" },
    { id: "score", header: "Heat", cell: (row) => row.score.toFixed(2), sortValue: (row) => row.score, align: "right", primary: true },
    { id: "share", header: "Share", cell: (row) => `${(row.share * 100).toFixed(1)}%`, sortValue: (row) => row.share, align: "right" },
  ];
  return <DataTable label="Events by country" columns={columns} rows={data.countries} rowKey={(row) => row.code} onRowClick={(row) => onSelect(row.code)} rowActionLabel="Show in the panel" />;
}

/** A currency against the dollar; the dollar itself is its index ("DX-Y.NYB +0.88%"). */
function currencyMove(row: MapCurrencyMove): string {
  if (row.return_pct === null || row.return_pct === undefined) return "";
  return row.currency === "USD" ? `dollar index (${row.symbol}) ${signedPct(row.return_pct)}` : `${signedPct(row.return_pct)} against the dollar`;
}

export function MarketsTable({ data, onSelect }: { data: MapMarketsOut; onSelect: (code: string) => void }) {
  const columns: Column<MapCountryMarket>[] = [
    { id: "name", header: "Country", cell: (row) => row.name, sortValue: (row) => row.name, primary: true },
    { id: "symbol", header: "Fund or index", cell: (row) => row.reference.symbol || "none", sortValue: (row) => row.reference.symbol },
    { id: "return", header: "Change", cell: (row) => (row.return_pct === null || row.return_pct === undefined ? <span className="text-muted">{row.missing}</span> : signedPct(row.return_pct)), sortValue: (row) => row.return_pct ?? undefined, align: "right", primary: true },
    { id: "asof", header: "Last close", cell: (row) => (row.as_of ? formatDate(row.as_of) : ""), sortValue: (row) => row.as_of ?? undefined },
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
    { id: "asof", header: "Last close", cell: (row) => (row.as_of ? formatDate(row.as_of) : "") },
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
    { id: "located", header: "Stories from here", cell: (row) => row.located, sortValue: (row) => row.located, align: "right", primary: true },
    { id: "mentioned", header: "Stories that name it", cell: (row) => row.mentioned, sortValue: (row) => row.mentioned, align: "right" },
  ];
  const linkColumns: Column<MapLink>[] = [
    { id: "source", header: "From", cell: (link) => codeName(link.source), primary: true },
    { id: "relation", header: "How", cell: (link) => link.relation.replace(/_/g, " "), primary: true },
    { id: "target", header: "To", cell: (link) => codeName(link.target), primary: true },
    { id: "kind", header: "Made by", cell: (link) => (link.kind === "inferred" ? "Inferred by a model" : "Found by code"), sortValue: (link) => link.kind },
    { id: "rationale", header: "Why", cell: (link) => (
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
