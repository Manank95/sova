import { Fragment, useState, type ReactNode } from "react";
import type { ScoreboardFilters } from "../../api/intel";
import type { BaselineStat, ScoreboardOut, ScoreboardRow } from "../../api/types";
import { formatPct } from "../../lib/format";
import { PHONE, useMediaQuery } from "../../lib/useMediaQuery";
import { useMe } from "../../shell/MeContext";
import { Accuracy, Badge, cx, GLOSSARY, Help, Icon, MoneyText, Tooltip } from "../../ui";
import { ruleName, useRowNames } from "./names";
import { RowDetail } from "./RowDetail";
import { againstText, followedWithheld, notFollowedText, pairedText } from "./scoreWords";

/** Beside the docked chat the simple rule and then the paper result leave the row; the bar's
 * tick and the opened row still have them. */
const RULE_ONLY = "hidden @min-[72rem]:table-cell";
const PAPER_ONLY = "hidden @min-[56rem]:table-cell";

const none = <span className="text-muted">none</span>;

const VERSION_WORD = { staged: "staged", active: "in force", retired: "retired", rejected: "rejected" } as const;

function Name({ row, name }: { row: ScoreboardRow; name: string }) {
  const version = row.skill_version;
  return (
    <span className="flex min-w-0 flex-col">
      <span className="font-semibold [overflow-wrap:anywhere]">{name}</span>
      {!version && name !== row.key && <span className="text-meta break-all text-muted">{row.key}</span>}
      {version && (
        <span className="mt-0.5 flex flex-wrap items-center gap-1.5 text-muted">
          <Badge tone={version.status === "active" ? "info" : "neutral"}>{VERSION_WORD[version.status]}</Badge>
          {row.agent ? `calls of ${row.agent}` : "no scored agent"}
        </span>
      )}
    </span>
  );
}

function Skill({ row, name, reference }: { row: ScoreboardRow; name: string; reference: number }) {
  const rules = (row.baselines ?? []).filter((rule): rule is typeof rule & { brier: number } => typeof rule.brier === "number");
  return <Accuracy brier={row.brier} reference={reference} baselines={rules.map((rule) => ({ label: ruleName(rule.label), brier: rule.brier }))} subject={name} />;
}

/** The rule it does worst against; the others are in the row's detail. */
function Against({ row, reference }: { row: ScoreboardRow; reference: number }) {
  const rules = row.baselines ?? [];
  if (rules.length === 0) return <span className="text-muted">{row.is_baseline ? "it is one" : "no rule set"}</span>;
  const gap = (rule: BaselineStat) => (rule.comparison === "paired" ? (rule.paired?.mean_diff ?? -Infinity) : -Infinity);
  const hardest = rules.reduce((worst, rule) => (gap(rule) > gap(worst) ? rule : worst));
  return (
    <Tooltip content={rules.map((rule) => <span key={rule.key} className="block">{`${ruleName(rule.label)}: ${pairedText(rule)}`}</span>)}>
      <span tabIndex={0} className="block max-w-72 min-w-44">
        <span className="block">{againstText(hardest, reference)}</span>
        <span className="block truncate text-muted">
          {rules.length > 1 && `1 of ${rules.length}: `}
          {ruleName(hardest.label)}
        </span>
      </span>
    </Tooltip>
  );
}

function Followed({ row, by, delayed }: { row: ScoreboardRow; by: ScoreboardFilters["by"]; delayed: boolean }) {
  const me = useMe();
  const followed = row.followed;
  if (!followed) return <span className="text-muted">{notFollowedText(me, by, row, delayed)}</span>;
  return (
    <span className="flex flex-col sm:whitespace-nowrap">
      <MoneyText value={followed.net} signed digits={2} />
      <span className="text-muted">
        {followed.followed} of {followed.calls} followed, {followed.wins} of {followed.closed} won
      </span>
    </span>
  );
}

/** How many calls were scored and are waiting, and how many of the scored ones were made with
 * owner notes in the prompt (M4): a score that rests on notes is not the agent's own record. */
function Scored({ row }: { row: ScoreboardRow }) {
  const steered = row.steered_n ?? 0;
  return (
    <span className="flex flex-col whitespace-nowrap">
      <span>{row.scored}</span>
      {row.open > 0 && <span className="text-muted">{row.open} open</span>}
      {steered > 0 && (
        <span className="text-muted" title={`${steered} of the scored calls of ${row.key} were made with owner notes in the prompt`}>
          ({steered} with notes)
        </span>
      )}
    </span>
  );
}

interface Section {
  id: "scored" | "waiting" | "rules";
  /** The line that opens it; the first section has none and is always open. */
  title?: string;
  rows: ScoreboardRow[];
}

function sectionsOf(rows: ScoreboardRow[]): Section[] {
  const forecasters = rows.filter((row) => !row.is_baseline);
  const sections: Section[] = [
    { id: "scored", rows: forecasters.filter((row) => row.scored > 0) },
    { id: "waiting", title: "Waiting for a first score", rows: forecasters.filter((row) => row.scored === 0) },
    { id: "rules", title: "The simple rules themselves", rows: rows.filter((row) => row.is_baseline) },
  ];
  const filled = sections.filter((section) => section.rows.length > 0);
  // A selection with no scored forecaster still opens on something.
  if (filled[0]?.title) filled[0] = { ...filled[0], title: undefined };
  return filled;
}

interface ScoreboardProps {
  data: ScoreboardOut;
  filters: ScoreboardFilters;
  /** The open row's key, from the address. */
  open?: string;
  onOpen: (key: string | undefined) => void;
}

/**
 * One row per agent (or strategy), in the server's order: most accurate first. The rows with
 * nothing scored and the simple rules sit under their own line, closed until asked for. Opening
 * a row shows how it did in detail and its calls. Cards on a phone. By skill version (the
 * owner's, M5): one row per version, grouped by skill.
 */
export function Scoreboard({ data, filters, open, onOpen }: ScoreboardProps) {
  const phone = useMediaQuery(PHONE);
  const nameOf = useRowNames(filters.by, data.rows);
  const [unfolded, setUnfolded] = useState<ReadonlySet<string>>(new Set());
  // A skill version's row has no calibration of its own to open (M5): its calls are its agent's.
  const versions = filters.by === "skill_version";
  const opens = !versions;
  const toggle = (row: ScoreboardRow) => onOpen(open === row.key ? undefined : row.key);
  const opener = (row: ScoreboardRow, children?: ReactNode) =>
    !opens ? null : (
      <button
        type="button"
        aria-expanded={open === row.key}
        aria-label={`${open === row.key ? "Hide" : "Show"} the details and calls of ${nameOf(row)}`}
        onClick={(event) => {
          event.stopPropagation();
          toggle(row);
        }}
        className="inline-flex min-h-8 min-w-6 items-center justify-center gap-1 rounded-cell text-left text-muted hover:text-text"
      >
        <Icon name="chevronRight" size={14} className={cx("transition-transform duration-150 ease-out", open === row.key && "rotate-90")} />
        {children}
      </button>
    );
  const hit = (row: ScoreboardRow) => (row.hit_rate === null ? none : formatPct(row.hit_rate * 100, 0));
  const withheld = followedWithheld(data.notes);
  const detail = (row: ScoreboardRow) => <RowDetail filters={filters} row={row} name={nameOf(row)} />;
  // The versions of one skill sit together, newest first, so a version on trial is read beside
  // the one it replaced; rules and followed results are per agent and are left out.
  const sections: Section[] = versions
    ? [{ id: "scored", rows: [...data.rows].sort((a, b) => (a.skill_version?.skill ?? a.key).localeCompare(b.skill_version?.skill ?? b.key) || (b.skill_version?.version ?? 0) - (a.skill_version?.version ?? 0)) }]
    : sectionsOf(data.rows);
  const isOpen = (section: Section) => !section.title || unfolded.has(section.id) || section.rows.some((row) => row.key === open);
  const fold = (section: Section) => (
    <button
      type="button"
      aria-expanded={isOpen(section)}
      onClick={() =>
        setUnfolded((current) => {
          const next = new Set(current);
          if (!next.delete(section.id)) next.add(section.id);
          return next;
        })
      }
      className="inline-flex h-row w-full items-center gap-2 px-pad text-left text-muted hover:text-text"
    >
      <Icon name="chevronRight" size={14} className={cx("transition-transform duration-150 ease-out", isOpen(section) && "rotate-90")} />
      {section.title} ({section.rows.length})
    </button>
  );

  if (phone) {
    const field = (label: string, value: ReactNode) => (
      <div className="flex items-baseline justify-between gap-3">
        <dt className="shrink-0 text-muted">{label}</dt>
        <dd className="m-0 min-w-0">{value}</dd>
      </div>
    );
    return (
      <div className="font-data text-data">
        {sections.map((section) => (
          <Fragment key={section.id}>
            {section.title && <div className="border-b border-line">{fold(section)}</div>}
            {isOpen(section) && (
              <ul aria-label={section.title ?? "Scoreboard"} className="m-0 flex list-none flex-col p-0">
                {section.rows.map((row) => (
                  <li key={row.key} className="flex flex-col gap-2 border-b border-line p-pad last:border-b-0">
                    <Name row={row} name={nameOf(row)} />
                    <Skill row={row} name={nameOf(row)} reference={data.reference_brier} />
                    <dl className="m-0 flex flex-col gap-1">
                      {!versions && row.baselines && row.baselines.length > 0 && field("Simple rule to beat", <Against row={row} reference={data.reference_brier} />)}
                      {field("Came true", hit(row))}
                      {field("Scored calls", <Scored row={row} />)}
                      {!versions && field("Paper result", <Followed row={row} by={filters.by} delayed={withheld} />)}
                    </dl>
                    {opener(row, <span className="text-accent underline underline-offset-2">Details and calls</span>)}
                    {opens && open === row.key && <div className="font-ui">{detail(row)}</div>}
                  </li>
                ))}
              </ul>
            )}
          </Fragment>
        ))}
      </div>
    );
  }

  const th = "h-row border-b border-line px-3 text-data font-normal whitespace-nowrap text-muted last:pr-pad";
  const td = "px-3 py-cell align-top last:pr-pad";
  const columns = versions ? 5 : 7;
  return (
    <div className="sv-scroll @container relative overflow-x-auto">
      <table aria-label="Scoreboard" className="w-full border-collapse font-data text-data [&>tbody:last-child>tr:last-child]:border-b-0">
        <thead>
          <tr>
            <th scope="col" className="h-row w-9 border-b border-line pl-2">
              <span className="sr-only">Show details and calls</span>
            </th>
            <th scope="col" className={cx(th, "pl-1 text-left")}>
              {filters.by === "agent" ? "Forecaster" : filters.by === "strategy" ? "Strategy" : "Skill version"}
            </th>
            <th scope="col" className={cx(th, "w-56 text-left")}>
              Edge over guessing
              <Help about="Edge over guessing">{GLOSSARY.accuracy.text} The middle line of the bar is the coin flip; a white mark is a simple rule on the same calls.</Help>
            </th>
            {!versions && (
              <th scope="col" className={cx(th, RULE_ONLY, "text-left")}>
                Simple rule to beat
                <Help about="Simple rule to beat">{GLOSSARY.baseline.text} Points are points of accuracy. A range means the calls so far fit anything inside it.</Help>
              </th>
            )}
            <th scope="col" className={cx(th, "text-right")}>
              Came true
              <Help about="Came true">{GLOSSARY.hitRate.text}</Help>
            </th>
            <th scope="col" className={cx(th, "text-right")}>
              Scored calls
            </th>
            {!versions && (
              <th scope="col" className={cx(th, PAPER_ONLY, "text-left")}>
                Paper result
                <Help about="Paper result">Some calls are followed with a small paper position. This is what the closed ones made or lost, after fees.</Help>
              </th>
            )}
          </tr>
        </thead>
        {sections.map((section) => (
          <tbody key={section.id}>
            {section.title && (
              <tr className="border-b border-line">
                <td colSpan={columns} className="p-0">
                  {fold(section)}
                </td>
              </tr>
            )}
            {isOpen(section) &&
              section.rows.map((row) => (
                <Fragment key={row.key}>
                  <tr data-row={row.key} onClick={opens ? () => toggle(row) : undefined} className={cx("border-b border-line", opens && "cursor-pointer hover:bg-raised", opens && open === row.key && "bg-raised")}>
                    <td className="w-9 py-1 pl-2 align-top">{opener(row)}</td>
                    <th scope="row" className={cx(td, "min-w-44 pl-1 text-left font-normal")}>
                      <Name row={row} name={nameOf(row)} />
                    </th>
                    <td className={td}>
                      <Skill row={row} name={nameOf(row)} reference={data.reference_brier} />
                    </td>
                    {!versions && (
                      <td className={cx(td, RULE_ONLY)}>
                        <Against row={row} reference={data.reference_brier} />
                      </td>
                    )}
                    <td className={cx(td, "text-right")}>{hit(row)}</td>
                    <td className={cx(td, "text-right")}>
                      <Scored row={row} />
                    </td>
                    {!versions && (
                      <td className={cx(td, PAPER_ONLY)}>
                        <Followed row={row} by={filters.by} delayed={withheld} />
                      </td>
                    )}
                  </tr>
                  {opens && open === row.key && (
                    <tr className="border-b border-line bg-bg">
                      <td colSpan={columns} className="p-pad font-ui">
                        {detail(row)}
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
          </tbody>
        ))}
      </table>
    </div>
  );
}
