import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { useState, type ReactNode } from "react";
import { explainError } from "../api/errors";
import { activateSkillVersion, rejectSkillVersion } from "../api/mutate";
import { skillVersionQuery } from "../api/review";
import type { DiffLine, SkillVersionDetail, TrialFigures } from "../api/types";
import { formatStamp } from "../lib/format";
import { RefList, useOpenRef } from "../shell/chat/refs";
import { canControl, useControl } from "../shell/controls";
import { useMe } from "../shell/MeContext";
import { Badge, Button, Checkbox, ConfirmDialog, cx, Disclosure, EmptyState, ErrorState, Help, Icon, PageHeader, Panel, SkeletonRows, Untrusted } from "../ui";
import { Facts, Note, ReviewerWords, WRAP } from "./review/parts";
import { STATUS_TONE, STATUS_WORD } from "./review/SkillVersions";

const route = getRouteApi("/review/skill-versions/$id");

const MARK: Record<DiffLine["kind"], { mark: string; word: string; className: string }> = {
  hunk: { mark: "@@", word: "", className: "text-muted" },
  context: { mark: " ", word: "unchanged:", className: "" },
  add: { mark: "+", word: "added:", className: "border-l-2 border-gain" },
  del: { mark: "\u2212", word: "removed:", className: "border-l-2 border-loss" },
};

/**
 * A unified diff as text lines. Every line is plain text with its direction isolated, so a
 * line of a model-written draft cannot reorder its neighbours, link out or style itself. The
 * kind of a line is its mark (+, −) and a word for screen readers, never colour alone.
 */
function Diff({ lines, label }: { lines: readonly DiffLine[]; label: string }) {
  if (lines.length === 0) return <p className="m-0 text-ui text-muted">No change: the text is the same.</p>;
  return (
    <div role="region" aria-label={label} dir="ltr" className="overflow-x-auto rounded-control border border-line bg-bg py-1 font-data text-data">
      {lines.map((line, index) => {
        const how = MARK[line.kind];
        return (
          <div key={index} data-diff={line.kind} className={cx("flex min-w-0 gap-2 px-2", how.className)}>
            <span aria-hidden="true" className={cx("w-4 shrink-0 text-right select-none", line.kind === "add" ? "text-gain" : line.kind === "del" ? "text-loss" : "text-muted")}>
              {line.kind === "hunk" ? "" : how.mark}
            </span>
            {how.word && <span className="sr-only">{how.word} </span>}
            <Untrusted className={cx("min-w-0 whitespace-pre-wrap", WRAP, line.kind === "hunk" && "text-muted")}>
              {(line.segments ?? []).length > 0 ? <Segments line={line} /> : line.text || "\u00a0"}
            </Untrusted>
          </div>
        );
      })}
    </div>
  );
}

/**
 * A changed line in parts: what differs from its paired line is outlined, so a one-character
 * change in a long line is seen. The server has already made the hidden visible: trailing
 * whitespace as ·, any character outside printable ASCII as ⟨U+XXXX⟩.
 */
function Segments({ line }: { line: DiffLine }) {
  return (
    <>
      {(line.segments ?? []).map((segment, index) =>
        segment.changed ? (
          <span key={index} data-changed className={cx("rounded-cell px-px font-semibold underline decoration-2 underline-offset-2", line.kind === "add" ? "decoration-gain" : "decoration-loss")}>
            <span className="sr-only">[changed: </span>
            {segment.text || "\u00a0"}
            <span className="sr-only">]</span>
          </span>
        ) : (
          <span key={index}>{segment.text}</span>
        ),
      )}
    </>
  );
}

/** The version's whole text, as plain text lines. */
function FullText({ detail }: { detail: SkillVersionDetail }) {
  return (
    <Disclosure boxed summary={`The whole text of v${detail.version} (${detail.chars.toLocaleString("en-US")} characters, plain text)`}>
      <div dir="ltr" className="flex flex-col font-data text-data" data-fulltext>
        {detail.content.split("\n").map((line, index) => (
          <Untrusted key={index} className={cx("block whitespace-pre-wrap", WRAP)}>
            {line || "\u00a0"}
          </Untrusted>
        ))}
      </div>
    </Disclosure>
  );
}

function Trial({ trial }: { trial: TrialFigures }) {
  return (
    <section aria-label="Trial" className="flex flex-col gap-1.5 rounded-panel border border-line bg-surface p-pad">
      <h2 className="m-0 text-ui font-semibold">Trial on the scoreboard</h2>
      <p className="m-0 text-ui">{trial.line}</p>
      {(trial.steered ?? 0) > 0 && (
        <p className="m-0 text-ui">
          {trial.steered} of its scored calls were made with owner notes in the prompt: they are the notes&apos; judgement as much as this version&apos;s.
        </p>
      )}
      <Note>
        Calls of {trial.agent ?? "its agent"} made under this version carry its id; the scoreboard (Calls, by skill version) shows them beside the previous version. It is judged after {trial.judge_after} scored calls against the previous version&apos;s last {trial.previous_last}.
      </Note>
    </section>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col">
      <dt className="text-data text-muted">{label}</dt>
      <dd className={cx("m-0 text-ui", WRAP)}>{children}</dd>
    </div>
  );
}

const who = (actor: string | null | undefined) => (!actor ? "" : actor === "owner" ? " by the owner (CLI)" : " by the owner");

/** What the version would replace, as the dialog first saw it. */
interface Opened {
  activeId: string | null;
  activeVersion: number | null;
  status: SkillVersionDetail["status"];
}

/** Why the dialog must not submit any more: the state it opened on has moved. */
function moved(opened: Opened, live: SkillVersionDetail | undefined): string | null {
  if (!live) return "This version could not be read again.";
  const now = live.active?.id ?? null;
  if (now !== opened.activeId) return `v${live.active?.version ?? "none"} is in force now, not ${opened.activeVersion === null ? "no version" : `v${opened.activeVersion}`}, which this dialog was opened on.`;
  if (live.status !== opened.status) return `This version is ${live.status} now.`;
  return null;
}

/**
 * Activate (a staged draft) or roll back (a retired version). Names the skill and its agent,
 * says in one line what changes, requires the "without a measured comparison" tick for a draft
 * that was never measured, and sends the version in force it OPENED on (lessons/0028).
 */
function ActivateDialog({ detail, live, onClose }: { detail: SkillVersionDetail; live: SkillVersionDetail | undefined; onClose: () => void }) {
  const control = useControl();
  const [opened] = useState<Opened>(() => ({ activeId: detail.active?.id ?? null, activeVersion: detail.active?.version ?? null, status: detail.status }));
  const [ticked, setTicked] = useState(false);
  const rollback = detail.status === "retired";
  const needsAck = detail.needs_unevaluated_ack;
  const reader = detail.agent ? `${detail.agent} reads` : "Agents read";
  const instead = opened.activeVersion === null ? "" : ` instead of v${opened.activeVersion}`;
  return (
    <ConfirmDialog
      open
      onOpenChange={(open) => !open && onClose()}
      title={rollback ? `Roll back ${detail.skill} to v${detail.version}` : `Activate ${detail.skill} v${detail.version}`}
      description={`${reader} ${detail.skill} v${detail.version}${instead} from its next call.`}
      confirmLabel={rollback ? "Roll back" : "Activate version"}
      ready={!needsAck || ticked}
      stale={moved(opened, live)}
      onConfirm={(reason, attemptKey) =>
        control(
          activateSkillVersion(detail.id, { reason, expected_active_id: opened.activeId, unevaluated_ack: needsAck && ticked }),
          attemptKey,
          rollback ? `${detail.skill} rolled back to v${detail.version}` : `${detail.skill} v${detail.version} is in force`,
        )
      }
    >
      {detail.model_written && <p className="m-0 text-ui">This text was written by the weekly reviewer model. Read the changes on the page before activating it: they are shown there as plain text.</p>}
      {needsAck && (
        <div className="rounded-control border border-signal p-3">
          <Checkbox checked={ticked} onChange={setTicked} className="text-ui">
            I am activating this without a measured comparison. It was never replayed against past calls; its trial on the scoreboard is the first measure of it.
          </Checkbox>
        </div>
      )}
      <p className="m-0 text-data text-muted">
        {opened.activeVersion === null
          ? "No version is in force now."
          : `Activating retires v${opened.activeVersion}; it is kept, not deleted. To undo, open v${opened.activeVersion} from the skill's versions and activate it: the same dialog rolls back.`}
      </p>
    </ConfirmDialog>
  );
}

function RejectDialog({ detail, live, onClose }: { detail: SkillVersionDetail; live: SkillVersionDetail | undefined; onClose: () => void }) {
  const control = useControl();
  const [opened] = useState<Opened>(() => ({ activeId: detail.active?.id ?? null, activeVersion: detail.active?.version ?? null, status: detail.status }));
  const status = live && live.status !== opened.status ? `This version is ${live.status} now.` : null;
  return (
    <ConfirmDialog
      open
      onOpenChange={(open) => !open && onClose()}
      title={`Reject ${detail.skill} v${detail.version}`}
      description="The draft is marked rejected with your reason and kept for the record. No agent ever reads it, and the weekly review does not draft the same text again for 28 days. Nothing else changes."
      confirmLabel="Reject version"
      stale={status}
      onConfirm={(reason, attemptKey) => control(rejectSkillVersion(detail.id, reason), attemptKey, `${detail.skill} v${detail.version} rejected; nothing was changed`)}
    />
  );
}

function Page({ id }: { id: string }) {
  const { data, error, isPending, refetch } = useQuery(skillVersionQuery(id));
  const [deciding, setDeciding] = useState<{ decision: "activate" | "reject"; detail: SkillVersionDetail } | null>(null);
  const openRef = useOpenRef();
  if (isPending) return <SkeletonRows rows={8} label="Loading the skill version" />;
  if (error) return <ErrorState explanation={explainError(error, "This skill version")} onRetry={() => void refetch()} />;
  const e = data.evaluation;
  const base = data.status === "active" ? (data.parent_version !== null ? `v${data.parent_version}, the version it replaced` : "nothing") : data.active ? `v${data.active.version}, the version in force` : "nothing";
  const canRoll = data.status === "retired";
  // A version from the seed pack was not drafted from evidence: no empty card for it.
  const hasEvidence = Boolean(e.judge || e.evaluation_note || e.held_back || (e.facts ?? []).length || (e.refs ?? []).length || (e.model && Object.values(e.model).some(Boolean)));
  return (
    <div className="flex flex-col gap-gap">
      <PageHeader
        crumbs={[
          { label: "Review", to: "/review" },
          { label: "Skill versions", to: "/review?tab=skills" },
        ]}
        title={
          <span className="break-all">
            {data.skill} v{data.version}
          </span>
        }
        meta={
          <>
            <Badge tone={STATUS_TONE[data.status]}>{STATUS_WORD[data.status]}</Badge>
            {data.model_written && e.evaluated !== true && <Badge>Never measured</Badge>}
            <span>{data.origin === "review.weekly" ? "Drafted by the weekly review" : data.origin}, {formatStamp(data.created_at)}</span>
          </>
        }
      />
      {(data.status === "staged" || canRoll) && (
        <div className="flex flex-col gap-2">
          {!data.can_activate && data.why_not && (
            <p role="note" className="m-0 flex items-start gap-1.5 text-ui">
              <Icon name="warn" className="mt-0.5 shrink-0 text-signal" />
              <span className={WRAP}>It cannot go into force: {data.why_not}.</span>
            </p>
          )}
          <div className="flex flex-wrap gap-2">
            <Button variant="primary" disabled={!data.can_activate} onClick={() => setDeciding({ decision: "activate", detail: data })}>
              {canRoll ? "Activate (roll back)" : "Review and activate"}
            </Button>
            {data.status === "staged" && <Button onClick={() => setDeciding({ decision: "reject", detail: data })}>Reject</Button>}
          </div>
        </div>
      )}
      <div className="grid items-start gap-gap @min-[64rem]:grid-cols-[minmax(0,1fr)_minmax(0,26rem)]">
        <div className="flex min-w-0 flex-col gap-gap">
          {data.model_written && (
            <p role="note" className="m-0 flex items-start gap-1.5 rounded-control border border-line bg-raised px-3 py-2 text-ui">
              <Icon name="warn" className="mt-0.5 shrink-0 text-signal" />
              <span>
                The text of this version and the reasons given for it were written by the weekly reviewer model. They are shown as plain text: no formatting, no links, nothing in them is followed.
                <Help about="the reviewer allowed to change">The reviewer can change only the marked reviewer region of the skill; the server refuses any version whose text outside it differs from the seed file by a single character.</Help>
              </span>
            </p>
          )}
          <section aria-label="Changes" className="flex min-w-0 flex-col gap-3">
            <h2 className="m-0 text-body font-semibold">
              Changes against {base}: {data.diff_added} line{data.diff_added === 1 ? "" : "s"} added, {data.diff_removed} removed
            </h2>
            <Diff lines={data.diff} label={`Changes of ${data.skill} v${data.version}`} />
            <FullText detail={data} />
          </section>
        </div>
        <div className="flex min-w-0 flex-col gap-gap">
          {data.trial && <Trial trial={data.trial} />}
          {hasEvidence && (
            <section aria-label="Evaluation" className="flex min-w-0 flex-col gap-3 rounded-panel border border-line bg-surface p-pad">
              <h2 className="m-0 text-ui font-semibold">Evidence and how it will be judged</h2>
              <ReviewerWords model={e.model} />
              {e.held_back && <Note>{e.held_back}</Note>}
              {e.judge && <p className="m-0 text-ui">{e.judge}</p>}
              {e.evaluation_note && <Note>{e.evaluation_note}</Note>}
              {(e.facts ?? []).length > 0 && <Facts facts={e.facts} />}
              {(e.refs ?? []).length > 0 && (
                <div>
                  <p className="m-0 mb-1 text-data text-muted">Calls it points at</p>
                  <RefList refs={e.refs ?? []} onOpen={openRef} label="Calls it points at" />
                </div>
              )}
            </section>
          )}
          <Panel title="About this version">
            <dl className="m-0 flex flex-col gap-3">
              <Fact label="Agent that reads it">{data.agent ?? "no scored agent records this skill"}</Fact>
              <Fact label="In force now">{data.active ? (data.active.id === data.id ? "this version" : `v${data.active.version}`) : "no version"}</Fact>
              {data.promoted_at && <Fact label="Activated">{`${formatStamp(data.promoted_at)}${who(data.promoted_by)}`}</Fact>}
              {data.decided_at && (
                <Fact label="Your last decision">
                  {formatStamp(data.decided_at)}
                  {data.decision_reason ? (
                    <>
                      {": "}
                      <Untrusted>{data.decision_reason}</Untrusted>
                    </>
                  ) : null}
                </Fact>
              )}
            </dl>
          </Panel>
        </div>
      </div>
      {deciding?.decision === "activate" && <ActivateDialog detail={deciding.detail} live={data} onClose={() => setDeciding(null)} />}
      {deciding?.decision === "reject" && <RejectDialog detail={deciding.detail} live={data} onClose={() => setDeciding(null)} />}
    </div>
  );
}

/** One skill version (M5), the owner's: read it, then activate, roll back or reject it. */
export default function SkillVersion() {
  const me = useMe();
  const { id } = route.useParams();
  if (!canControl(me)) {
    return (
      <div className="p-pad">
        <EmptyState icon="lock" title={me.viewing_as ? "Not available while previewing another person" : "Skill versions are the owner's"}>
          Which version of an agent's skill is in force is the owner&apos;s decision, and no access grant includes it.
        </EmptyState>
      </div>
    );
  }
  return (
    <div className="p-pad">
      <Page id={id} />
    </div>
  );
}
