import { Fragment, type ReactNode } from "react";
import type { ScoreboardFilters } from "../../api/intel";
import type { ScoreboardOut, ScoreboardRow } from "../../api/types";
import { formatPct } from "../../lib/format";
import { PHONE, useMediaQuery } from "../../lib/useMediaQuery";
import { useMe } from "../../shell/MeContext";
import { Badge, cx, Icon, MoneyText } from "../../ui";
import { BrierStrip } from "./BrierStrip";
import { RowDetail } from "./RowDetail";
import { followedWithheld, notFollowedText, pairedText } from "./scoreWords";

const none = <span className="text-muted">none</span>;

const VERSION_WORD = { staged: "staged", active: "in force", retired: "retired", rejected: "rejected" } as const;

function Name({ row }: { row: ScoreboardRow }) {
  const version = row.skill_version;
  return (
    <span className="flex min-w-0 flex-col">
      <span className="font-ui font-semibold break-all">{row.key}</span>
      {row.is_baseline && <span className="text-muted">baseline{row.baseline_of ? ` of ${row.baseline_of}` : ""}</span>}
      {version && (
        <span className="flex flex-wrap items-center gap-1 text-muted">
          <Badge tone={version.status === "active" ? "gain" : "neutral"}>{VERSION_WORD[version.status]}</Badge>
          {row.agent ? `calls of ${row.agent}` : "no scored agent"}
        </span>
      )}
    </span>
  );
}

function Brier({ row, reference }: { row: ScoreboardRow; reference: number }) {
  return (
    <span className="flex items-center gap-2">
      <span className="w-11 shrink-0 text-right">{row.brier === null ? none : row.brier.toFixed(3)}</span>
      <BrierStrip brier={row.brier} reference={reference} baselines={row.baselines ?? []} subject={row.key} />
    </span>
  );
}

function Against({ row }: { row: ScoreboardRow }) {
  const baselines = row.baselines ?? [];
  if (baselines.length === 0) return <span className="text-muted">no baseline</span>;
  return (
    <ul className="m-0 flex list-none flex-col gap-0.5 p-0">
      {baselines.map((baseline) => (
        <li key={baseline.key}>
          <span className="text-muted">{baseline.label}{typeof baseline.brier === "number" ? `, ${baseline.brier.toFixed(3)}` : ""}:</span> {pairedText(baseline)}
        </li>
      ))}
    </ul>
  );
}

function Followed({ row, by, delayed }: { row: ScoreboardRow; by: ScoreboardFilters["by"]; delayed: boolean }) {
  const me = useMe();
  const followed = row.followed;
  if (!followed) return <span className="text-muted">{notFollowedText(me, by, row, delayed)}</span>;
  return (
    <span className="flex flex-col">
      <MoneyText value={followed.net} signed digits={2} />
      <span className="text-muted">
        {followed.followed} of {followed.calls} followed, {followed.wins} of {followed.closed} closed won
      </span>
    </span>
  );
}

interface ScoreboardProps {
  data: ScoreboardOut;
  filters: ScoreboardFilters;
  /** The open row's key, from the address. */
  open?: string;
  onOpen: (key: string | undefined) => void;
}

/** How many calls were scored, and how many of them were made with owner notes in the
 * prompt (M4): a score that rests on notes is not the agent's own record. */
function Scored({ row }: { row: ScoreboardRow }) {
  const steered = row.steered_n ?? 0;
  if (steered === 0) return <>{row.scored}</>;
  return (
    <span title={`${steered} of the scored calls of ${row.key} were made with owner notes in the prompt`}>
      {row.scored}
      <span className="text-muted"> ({steered} with notes)</span>
    </span>
  );
}

/**
 * One row per agent (or strategy), in the server's order: best Brier first, rows with nothing
 * scored last. Opening a row shows its reliability diagram and its calls. Cards on a phone.
 * By skill version (the owner's, M5): one row per version, grouped by skill.
 */
export function Scoreboard({ data, filters, open, onOpen }: ScoreboardProps) {
  const phone = useMediaQuery(PHONE);
  const toggle = (row: ScoreboardRow) => onOpen(open === row.key ? undefined : row.key);
  // A skill version's row has no calibration of its own to open (M5): its calls are its agent's.
  const opens = filters.by !== "skill_version";
  const opener = (row: ScoreboardRow, children?: ReactNode) => !opens ? null : (
    <button
      type="button"
      aria-expanded={open === row.key}
      aria-label={`${open === row.key ? "Hide" : "Show"} the calibration and calls of ${row.key}`}
      onClick={() => toggle(row)}
      className="inline-flex min-h-6 items-center gap-1 rounded-cell text-left text-muted hover:text-text"
    >
      <Icon name={open === row.key ? "chevronDown" : "chevronRight"} size={14} className="shrink-0" />
      {children}
    </button>
  );
  const hit = (row: ScoreboardRow) => (row.hit_rate === null ? none : formatPct(row.hit_rate * 100, 0));
  // By skill version (M5) the versions of one skill sit together, newest first, so a version on
  // trial is read beside the one it replaced; baselines, followed P&L and the ledger's
  // evidence thresholds are per agent and are left out.
  const versions = filters.by === "skill_version";
  const rows = versions
    ? [...data.rows].sort((a, b) => (a.skill_version?.skill ?? a.key).localeCompare(b.skill_version?.skill ?? b.key) || (b.skill_version?.version ?? 0) - (a.skill_version?.version ?? 0))
    : data.rows;

  if (phone) {
    return (
      <ul aria-label="Scoreboard" className="m-0 flex list-none flex-col p-0 font-data text-data">
        {rows.map((row) => (
          <li key={row.key} className={cx("flex flex-col gap-1.5 border-b border-line p-pad last:border-b-0", row.is_baseline && "bg-bg")}>
            <Name row={row} />
            <dl className="m-0 flex flex-col gap-1">
              <div className="flex items-baseline justify-between gap-3"><dt className="text-muted">Scored</dt><dd className="m-0"><Scored row={row} /></dd></div>
              <div className="flex items-baseline justify-between gap-3"><dt className="text-muted">Came true</dt><dd className="m-0">{hit(row)}</dd></div>
              <div className="flex items-center justify-between gap-3"><dt className="text-muted">Brier, lower is better</dt><dd className="m-0"><Brier row={row} reference={data.reference_brier} /></dd></div>
              {!versions && <div className="flex items-baseline justify-between gap-3"><dt className="shrink-0 text-muted">Against baseline</dt><dd className="m-0 min-w-0 text-right"><Against row={row} /></dd></div>}
              {!versions && <div className="flex items-baseline justify-between gap-3"><dt className="shrink-0 text-muted">Followed calls, paper P&L</dt><dd className="m-0 text-right"><Followed row={row} by={filters.by} delayed={followedWithheld(data.notes)} /></dd></div>}
            </dl>
            <p className="m-0 text-muted">{row.open} open, {row.unscorable} unscorable.{versions ? "" : ` ${row.evidence.text}`}</p>
            {opener(row, <span className="text-accent underline underline-offset-2">Calibration and calls</span>)}
            {opens && open === row.key && <div className="font-ui"><RowDetail filters={filters} rowKey={row.key} /></div>}
          </li>
        ))}
      </ul>
    );
  }

  // Beside the docked chat the table is narrow: Unscorable and Evidence leave it so that
  // "Followed calls, paper P&L" stays in view. A row's own detail still has its calls.
  const NARROW = "hidden @min-[68rem]:table-cell";
  const th = "h-row border-b border-line px-2 text-data font-normal whitespace-nowrap text-muted";
  return (
    <div className="sv-scroll @container relative overflow-x-auto">
      <table aria-label="Scoreboard" className="w-full border-collapse font-data text-data">
        <thead>
          <tr>
            <th scope="col" className={cx(th, "w-7")}><span className="sr-only">Show calibration and calls</span></th>
            <th scope="col" className={cx(th, "text-left")}>{filters.by === "agent" ? "Agent" : filters.by === "strategy" ? "Strategy" : "Skill version"}</th>
            <th scope="col" className={cx(th, "text-right")}>Scored</th>
            <th scope="col" className={cx(th, "text-right")}>Came true</th>
            <th scope="col" className={cx(th, "text-left")}>Brier, lower is better</th>
            {!versions && <th scope="col" className={cx(th, "text-left")}>Against its baseline, paired</th>}
            <th scope="col" className={cx(th, "text-right")}>Open</th>
            <th scope="col" className={cx(th, NARROW, "text-right")}>Unscorable</th>
            {!versions && <th scope="col" className={cx(th, "text-left whitespace-normal")}>Followed calls, paper P&L</th>}
            {!versions && <th scope="col" className={cx(th, NARROW, "text-left")}>Evidence</th>}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <Fragment key={row.key}>
              <tr data-row={row.key} className={cx("border-b border-line", row.is_baseline && "bg-bg")}>
                <td className="w-7 px-1 py-1 align-top">{opener(row)}</td>
                <th scope="row" className="min-w-48 px-2 py-1 text-left align-top font-normal"><Name row={row} /></th>
                <td className="px-2 py-1 text-right align-top whitespace-nowrap"><Scored row={row} /></td>
                <td className="px-2 py-1 text-right align-top">{hit(row)}</td>
                <td className="px-2 py-1 align-top"><Brier row={row} reference={data.reference_brier} /></td>
                {!versions && <td className="max-w-80 min-w-52 px-2 py-1 align-top"><Against row={row} /></td>}
                <td className="px-2 py-1 text-right align-top">{row.open}</td>
                <td className={cx(NARROW, "px-2 py-1 text-right align-top")}>{row.unscorable}</td>
                {!versions && <td className="max-w-56 min-w-36 px-2 py-1 align-top"><Followed row={row} by={filters.by} delayed={followedWithheld(data.notes)} /></td>}
                {!versions && <td className={cx(NARROW, "max-w-72 min-w-40 px-2 py-1 align-top text-muted")}>{row.evidence.text}</td>}
              </tr>
              {opens && open === row.key && (
                <tr className="border-b border-line bg-bg">
                  <td />
                  <td colSpan={9} className="px-2 py-3 font-ui">
                    <RowDetail filters={filters} rowKey={row.key} />
                  </td>
                </tr>
              )}
            </Fragment>
          ))}
        </tbody>
      </table>
    </div>
  );
}
