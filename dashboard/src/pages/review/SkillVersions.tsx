import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { explainError } from "../../api/errors";
import { skillsQuery, skillVersionsQuery } from "../../api/review";
import type { SkillRow, SkillStatus, SkillVersionRow } from "../../api/types";
import { formatStamp } from "../../lib/format";
import { Badge, DataTable, EmptyState, ErrorState, SkeletonRows, type Column, type Tone } from "../../ui";
import { Note } from "./parts";

export const STATUS_TONE: Record<SkillStatus, Tone> = { staged: "signal", active: "gain", retired: "neutral", rejected: "neutral" };
export const STATUS_WORD: Record<SkillStatus, string> = { staged: "Staged, waiting for you", active: "In force", retired: "Retired", rejected: "Rejected" };

const LINK = "text-accent underline underline-offset-2 hover:text-text";

function VersionLink({ id, label }: { id: string; label: string }) {
  return (
    <Link to="/review/skill-versions/$id" params={{ id }} className={LINK}>
      {label}
    </Link>
  );
}

const originWords = (origin: string) => (origin === "review.weekly" ? "drafted by the weekly review" : origin.startsWith("seed") ? "seed pack" : origin);

/** The staged versions of one skill, each a link to its page. */
function Staged({ skill }: { skill: SkillRow }) {
  const { data, error, isPending } = useQuery(skillVersionsQuery(skill.key));
  if (isPending) return <SkeletonRows rows={1} label={`Loading the staged versions of ${skill.key}`} />;
  if (error) return <p className="m-0 text-data text-muted">{explainError(error, "The versions").title}</p>;
  const staged = data.items.filter((version) => version.status === "staged");
  return (
    <>
      {staged.map((version) => (
        <li key={version.id} data-staged={version.id} className="flex min-w-0 flex-col gap-1 rounded-panel border border-line bg-surface p-pad">
          <p className="m-0 flex flex-wrap items-center gap-2 text-ui">
            <span className="font-semibold break-all">
              {skill.key} v{version.version}
            </span>
            <Badge tone="signal">Staged</Badge>
            {version.evaluated !== true && <Badge>Never measured</Badge>}
          </p>
          <p className="m-0 text-data text-muted">
            {version.origin === "review.weekly" ? "Drafted by the weekly review" : `From the ${originWords(version.origin)}`} for {skill.agent ?? "no scored agent"}, {formatStamp(version.created_at)}. Replaces v{skill.active?.version ?? "?"} if activated; {version.chars.toLocaleString("en-US")} characters.
          </p>
          <div>
            <VersionLink id={version.id} label={`Open ${skill.key} v${version.version}`} />
          </div>
        </li>
      ))}
    </>
  );
}

/** Every version of one skill, newest first, with the calls that record each. */
function Versions({ skill }: { skill: SkillRow }) {
  const { data, error, isPending } = useQuery(skillVersionsQuery(skill.key));
  if (isPending) return <SkeletonRows rows={2} label={`Loading the versions of ${skill.key}`} />;
  if (error) return <ErrorState compact explanation={explainError(error, "The versions")} />;
  const columns: Column<SkillVersionRow>[] = [
    { id: "version", header: "Version", primary: true, cell: (row) => <VersionLink id={row.id} label={`v${row.version}`} /> },
    { id: "status", header: "Status", cell: (row) => <Badge tone={STATUS_TONE[row.status]}>{STATUS_WORD[row.status]}</Badge> },
    { id: "origin", header: "Origin", cell: (row) => originWords(row.origin) },
    { id: "scored", header: "Scored calls", align: "right", cell: (row) => row.scored },
    { id: "brier", header: "Brier", align: "right", cell: (row) => (typeof row.brier === "number" ? row.brier.toFixed(3) : <span className="text-muted">none</span>) },
    { id: "when", header: "Made", cell: (row) => formatStamp(row.created_at) },
  ];
  return <DataTable label={`Versions of ${skill.key}`} columns={columns} rows={data.items} rowKey={(row) => row.id} />;
}

/**
 * Review › Skill versions (M5): the skills agents read, which version of each is in force, and
 * the versions the weekly review staged. Nothing here changes a skill: each version's page has
 * Activate and Reject, behind a confirm dialog.
 */
export default function SkillVersions() {
  const { data, error, isPending, refetch } = useQuery(skillsQuery);
  if (isPending) return <SkeletonRows rows={6} label="Loading the skills" />;
  if (error) return <ErrorState explanation={explainError(error, "The skills")} onRetry={() => void refetch()} />;
  const waiting = data.items.filter((skill) => skill.staged > 0);
  const columns: Column<SkillRow>[] = [
    { id: "skill", header: "Skill", primary: true, width: "min-w-56", cell: (row) => <span className="font-data break-all">{row.key}</span> },
    { id: "agent", header: "Its calls", cell: (row) => row.agent ?? <span className="text-muted">{row.reviewable ? "none" : "not reviewed"}</span> },
    {
      id: "active",
      header: "In force",
      cell: (row) =>
        row.active ? (
          <span className="flex flex-col">
            <VersionLink id={row.active.id} label={`v${row.active.version}`} />
            <span className="text-muted">{row.active.promoted_by ? "chosen by the owner" : originWords(row.active.origin)}</span>
          </span>
        ) : (
          <span className="text-muted">none</span>
        ),
    },
    { id: "staged", header: "Staged", align: "right", cell: (row) => (row.staged > 0 ? <Badge tone="signal">{row.staged}</Badge> : <span className="text-muted">0</span>) },
    { id: "trial", header: "Trial", width: "min-w-64", cell: (row) => (row.trial ? row.trial.line : row.reviewable ? <span className="text-muted">no trial</span> : <span className="text-muted">{row.why_not}</span>) },
  ];
  return (
    <div className="flex flex-col gap-6">
      <section aria-label="Staged skill versions" className="flex min-w-0 flex-col gap-2">
        <div>
          <h2 className="m-0 text-body font-semibold">Staged skill versions</h2>
          <Note>Drafted by the weekly review for the role skills of agents whose scored calls record their version, and only inside each skill's marked reviewer region (short calibration notes in plain text; the rest of the skill is fixed). A staged version is never read by any agent until you activate it; activating starts a trial on the scoreboard (Calls, by skill version).</Note>
        </div>
        {waiting.length === 0 ? (
          <EmptyState compact icon="check" title="No skill version is waiting">
            The weekly review stages a version only where a figure shows a problem; most weeks it stages none.
          </EmptyState>
        ) : (
          <ul className="m-0 flex max-w-3xl list-none flex-col gap-gap p-0">
            {waiting.map((skill) => (
              <Staged key={skill.key} skill={skill} />
            ))}
          </ul>
        )}
      </section>
      <section aria-label="Every skill" className="flex min-w-0 flex-col gap-2">
        <div>
          <h2 className="m-0 text-body font-semibold">Every skill</h2>
          <Note>Open a row for its versions. A retired version can be put back into force from its page: that is the rollback.</Note>
        </div>
        <DataTable label="Skills" columns={columns} rows={data.items} rowKey={(row) => row.key} expand={(row) => <Versions skill={row} />} expandLabel="versions" />
      </section>
    </div>
  );
}
