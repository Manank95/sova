import { Link } from "@tanstack/react-router";
import { memo, useMemo, useState, type ReactNode } from "react";
import type { ChatMessageOut, ChatPendingLaunch, ChatRef, ChatToolCall } from "../../api/types";
import { humanize } from "../../lib/format";
import { Button, Disclosure, Icon, InjectionFlag, Untrusted } from "../../ui";
import { canControl } from "../controls";
import { useMe } from "../MeContext";
import { ProposalItem } from "../proposals/ProposalItem";
import { useProposals } from "../proposals/useOpenProposals";
import { ChatNote, SawNotes } from "../memory/ChatNote";
import { ResearchRun } from "../research/ResearchRun";
import { AnswerText } from "./AnswerText";
import { cost, endLabel, explainStreamError, tokens } from "./explain";
import { LaunchCard } from "./LaunchCard";
import { RefList } from "./refs";
import { isOpen, type LiveTurn, type ToolLine } from "./store";

const VERB = { read: "reading", propose: "drafting", launch: "asking to queue" } as const;

const toLine = (call: ChatToolCall): ToolLine => ({ id: call.id, name: call.name, tier: call.tier, args: call.args ?? "", state: call.ok === false ? "failed" : "ok", summary: call.summary ?? "", refs: call.refs ?? [], truncated: call.truncated ?? false, ms: call.ms ?? 0 });

/** One line per tool call: what was read, how long it took, how many rows came back. The
 * tool's output itself is never shown. */
function ToolLines({ tools, label }: { tools: readonly ToolLine[]; label: string }) {
  if (tools.length === 0) return null;
  return (
    <ul aria-label={label} className="m-0 flex list-none flex-col gap-1 p-0 text-data text-muted">
      {tools.map((tool) => (
        <li key={tool.id} data-tool={tool.state} className="flex min-w-0 flex-wrap items-baseline gap-x-1.5">
          <span className="shrink-0">
            {VERB[tool.tier]} {humanize(tool.name)}
            {tool.state === "running" && "…"}
          </span>
          {tool.args && <Untrusted className="max-w-full truncate">{tool.args}</Untrusted>}
          {tool.state === "ok" && (
            <span className="shrink-0">
              {tool.ms} ms{tool.refs.length > 0 && `, ${tool.refs.length} ${tool.refs.length === 1 ? "row" : "rows"}`}
              {tool.truncated && ", shortened"}
            </span>
          )}
          {tool.state === "failed" && (
            <span className="flex min-w-0 basis-full items-start gap-1 text-text">
              <Icon name="fault" size={14} className="mt-0.5 shrink-0 text-fault" />
              <span className="min-w-0 [overflow-wrap:anywhere]">
                failed{tool.summary && ": "}
                {tool.summary && <Untrusted>{tool.summary}</Untrusted>}
              </span>
            </span>
          )}
        </li>
      ))}
    </ul>
  );
}

/** The tool calls of a reply: line by line while it is being written; once it is done the
 * ones that worked fold into one line, and one that failed stays in view. */
function Tools({ tools, writing }: { tools: readonly ToolLine[]; writing: boolean }) {
  if (tools.length === 0) return null;
  if (writing) return <ToolLines tools={tools} label="What was read" />;
  const failed = tools.filter((tool) => tool.state === "failed");
  const done = tools.filter((tool) => tool.state !== "failed");
  return (
    <>
      {done.length > 0 && (
        <Disclosure summary={`${done.length} ${done.length === 1 ? "lookup" : "lookups"} in Sova's records`}>
          <ToolLines tools={done} label="What was read" />
        </Disclosure>
      )}
      <ToolLines tools={failed} label="What could not be read" />
    </>
  );
}

const SOURCES_SHOWN = 4;

function Sources({ refs, onOpen }: { refs: readonly ChatRef[]; onOpen: (ref: ChatRef) => void }) {
  const [all, setAll] = useState(false);
  if (refs.length === 0) return null;
  // One more line is no longer than the button that would hide it.
  const folded = !all && refs.length > SOURCES_SHOWN + 1;
  return (
    <div className="border-t border-line pt-2">
      <p className="m-0 mb-1.5 text-data font-semibold">Sources</p>
      <RefList refs={folded ? refs.slice(0, SOURCES_SHOWN) : refs} onOpen={onOpen} label="Sources" />
      {folded && (
        <button type="button" onClick={() => setAll(true)} className="mt-1.5 text-data text-muted underline underline-offset-2 hover:text-text">
          Show all {refs.length} sources
        </button>
      )}
    </div>
  );
}

/**
 * A note of Sova's own (how a reply ended, what was drafted). Framed, with an icon: the
 * answer renderer has no way to produce either, so model text cannot pass for one.
 */
function Note({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return (
    <div data-note className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-control border border-line bg-raised px-3 py-2 text-data">
      <Icon name="info" size={14} className="shrink-0 text-info" />
      <span className="min-w-0 flex-1 basis-40">{children}</span>
      {action}
    </div>
  );
}

/** The proposal a turn drafted, as the owner's card. Nobody else is shown one. */
function ChatProposal({ id, summary, onOpen }: { id: string; summary: string; onOpen: (ref: ChatRef) => void }) {
  const me = useMe();
  const owner = canControl(me);
  const { items, list } = useProposals();
  if (!owner) return null;
  const proposal = items?.find((item) => item.id === id);
  const isPending = list.isPending;
  if (proposal) return <ProposalItem proposal={proposal} onOpenRef={onOpen} rejectLabel="Dismiss" />;
  return (
    <Note
      action={
        <Link to="/review" className="text-accent underline underline-offset-2">
          Open Review
        </Link>
      }
    >
      {isPending ? "Loading the drafted proposal" : "A proposal was drafted"}
      {summary && ": "}
      {summary && <Untrusted className="[overflow-wrap:anywhere]">{summary}</Untrusted>}.{" "}
      {/* Not in what this screen could read (the list failed, or it is older than the list
          goes): whether it still waits is not known here, so it is not claimed. */}
      {!isPending && "It is not in the list this screen could read; see Review for its state."}
    </Note>
  );
}

const idsOf = (tools: readonly ToolLine[], tier: ToolLine["tier"], kind: string) => tools.filter((tool) => tool.tier === tier && tool.state === "ok").flatMap((tool) => tool.refs.filter((ref) => ref.kind === kind).map((ref) => ({ id: ref.id, label: ref.label ?? "" })));

interface ReplyProps {
  text: string;
  tools: readonly ToolLine[];
  cited: readonly ChatRef[];
  refs: ReadonlyMap<number, ChatRef>;
  onOpen: (ref: ChatRef) => void;
  writing?: boolean;
  /** Under the answer: error lines, cards, the end label, the usage line. */
  children?: ReactNode;
}

function Reply({ text, tools, cited, refs, onOpen, writing = false, children }: ReplyProps) {
  return (
    <article aria-label="Reply" aria-busy={writing} className="flex min-w-0 flex-col gap-2.5">
      <p className="m-0 text-data font-semibold text-muted">Sova</p>
      <Tools tools={tools} writing={writing} />
      {text && <AnswerText source={text} refs={refs} onOpen={onOpen} />}
      {writing && <p className="m-0 text-data text-muted">{text ? "Writing" : tools.length > 0 ? "Working" : "Thinking"}…</p>}
      {children}
      <Sources refs={cited} onOpen={onOpen} />
    </article>
  );
}

function UserTurn({ text }: { text: string }) {
  return (
    <div aria-label="Your message" role="group" className="mt-3 ml-8 max-w-[85%] self-end rounded-panel border border-line bg-raised px-3 py-2 text-ui leading-relaxed whitespace-pre-wrap first:mt-0 [overflow-wrap:anywhere]">
      {text}
    </div>
  );
}

interface StoredProps {
  message: ChatMessageOut;
  refs: ReadonlyMap<number, ChatRef>;
  onOpen: (ref: ChatRef) => void;
  onCheckSaved: () => void;
}

/** One stored message. Memoised: while a reply streams in, the stored conversation above it
 * is neither re-rendered nor re-parsed. */
const StoredMessage = memo(function StoredMessage({ message, refs, onOpen, onCheckSaved }: StoredProps) {
  const tools = useMemo(() => (message.tool_calls ?? []).map(toLine), [message.tool_calls]);
  if (message.role === "user") return <UserTurn text={message.content} />;
  // A running reply the server no longer counts as alive was abandoned mid-turn.
  const writing = message.status === "running" && message.alive;
  const label = message.status === "complete" ? null : endLabel(message.status === "running" && !message.alive ? "abandoned" : message.status);
  return (
    <Reply text={message.content} tools={tools} cited={message.refs ?? []} refs={refs} onOpen={onOpen} writing={writing}>
      {idsOf(tools, "propose", "proposal").map((proposal) => (
        <ChatProposal key={proposal.id} id={proposal.id} summary={proposal.label} onOpen={onOpen} />
      ))}
      {idsOf(tools, "propose", "memory").map((note) => (
        <ChatNote key={note.id} id={note.id} onOpen={onOpen} />
      ))}
      {idsOf(tools, "launch", "research_run").map((run) => (
        <ResearchRun key={run.id} id={run.id} />
      ))}
      {/* A reply some other tab (or this one, before a reload) is still having written: the
          conversation re-reads itself until it is done (`Conversation`). */}
      {label && (
        <Note action={writing ? <Button onClick={onCheckSaved}>Read it now</Button> : undefined}>
          <span data-still-writing={writing ? "" : undefined} data-abandoned={message.status === "running" && !writing ? "" : undefined}>
            {label}
          </span>
        </Note>
      )}
      {typeof message.cost_usd === "number" && (
        <p className="m-0 text-meta text-muted">
          {tokens(message.tokens_in ?? 0)} tokens in, {tokens(message.tokens_out ?? 0)} out, {cost(message.cost_usd)}
          <SawNotes ids={message.memory_ids ?? []} />
        </p>
      )}
    </Reply>
  );
});

/** `[n]` means the same row for the whole conversation, whichever turn first read it. */
function refsOf(stored: readonly ChatMessageOut[]): Map<number, ChatRef> {
  const refs = new Map<number, ChatRef>();
  const keep = (ref: ChatRef) => typeof ref.n === "number" && refs.set(ref.n, ref);
  for (const message of stored) {
    (message.tool_calls ?? []).forEach((call) => (call.refs ?? []).forEach(keep));
    (message.refs ?? []).forEach(keep);
  }
  return refs;
}

/** The event behind a launch's summary was flagged by triage (`flagged` on the launch event
 * and on the pending launch). */
const flaggedOf = (launch: { flagged?: boolean | null } | null | undefined): boolean => launch?.flagged === true;

/** A launch the server dropped, or one the server cannot have queued: no card either way. */
const capped = (summary: string | null | undefined) => (summary ?? "").includes("research_daily_cap");

/** End states whose reply may not match what is saved: offer to read what is. */
const UNSURE: readonly LiveTurn["end"][] = ["cut", "unknown", "unconfirmed"];

interface TranscriptProps {
  stored: readonly ChatMessageOut[];
  live: readonly LiveTurn[];
  /** The launch the server holds for this conversation, waiting for the next message; null
   * when it holds none; undefined while that is not known (the conversation is being re-read
   * after a turn). */
  pending: ChatPendingLaunch | null | undefined;
  onOpen: (ref: ChatRef) => void;
  onConfirmLaunch: (token: string) => void;
  onCheckSaved: () => void;
}

/**
 * The conversation: what is stored on the server, then the turns written in this tab. A turn
 * of this tab is shown from what streamed (it has the error lines and the spend); the stored
 * copies of the same messages are left out.
 */
export function Transcript({ stored, live, pending, onOpen, onConfirmLaunch, onCheckSaved }: TranscriptProps) {
  const coveredKey = live.flatMap((turn) => (turn.ids ? [turn.ids.user, turn.ids.assistant] : [])).join(",");
  const messages = useMemo(() => {
    const covered = new Set(coveredKey.split(","));
    return stored.filter((message) => !covered.has(message.id));
  }, [stored, coveredKey]);
  const storedRefs = useMemo(() => refsOf(stored), [stored]);
  // A closed turn's message is shown as the server stored it, never as it was typed: the
  // server removes credential-like values before storing and says so in the message.
  const storedText = useMemo(() => new Map(stored.map((message) => [message.id, message.content])), [stored]);
  const refs = new Map(storedRefs);
  for (const turn of live) {
    for (const ref of [...turn.tools.flatMap((tool) => tool.refs), ...turn.cited]) if (typeof ref.n === "number") refs.set(ref.n, ref);
  }

  const lastLive = live[live.length - 1];
  const check = <Button onClick={onCheckSaved}>Check what was saved</Button>;
  // A confirmation is live only while it is the last thing said: the server drops it on any
  // other message. Until the stored conversation has been re-read, the last turn's own stands.
  const isPending = (token: string, turn: LiveTurn) => turn === lastLive && !isOpen(turn) && (pending === undefined || pending?.token === token);
  const shownByTurn = lastLive?.launches.some((launch) => launch.status === "needs_confirmation" && launch.token === pending?.token) ?? false;

  return (
    <div className="flex min-w-0 flex-col gap-4">
      {messages.map((message) => (
        <StoredMessage key={message.id} message={message} refs={storedRefs} onOpen={onOpen} onCheckSaved={onCheckSaved} />
      ))}
      {live.map((turn) => {
        const label = endLabel(turn.end);
        const usage = turn.usage;
        return (
          <div key={turn.key} className="contents">
            <UserTurn text={(turn.ids && storedText.get(turn.ids.user)) ?? turn.userText} />
            <Reply text={turn.text} tools={turn.tools} cited={turn.cited} refs={refs} onOpen={onOpen} writing={turn.end === "streaming"}>
              {turn.errors.map((error, index) => (
                <p key={index} role="alert" className="m-0 flex items-start gap-1.5 rounded-control border border-line bg-raised px-3 py-2 text-ui">
                  <Icon name="fault" className="mt-0.5 shrink-0 text-fault" />
                  <span className="min-w-0 [overflow-wrap:anywhere]">{explainStreamError(error)}</span>
                </p>
              ))}
              {turn.proposals.map((proposal) =>
                proposal.kind === "memory" ? (
                  <ChatNote key={proposal.proposal_id} id={proposal.proposal_id} onOpen={onOpen} />
                ) : (
                  <ChatProposal key={proposal.proposal_id} id={proposal.proposal_id} summary={proposal.summary} onOpen={onOpen} />
                ),
              )}
              {turn.launches.map((launch, index) => {
                if (launch.status === "queued" && launch.run_id) return <ResearchRun key={index} id={launch.run_id} />;
                if (launch.status === "needs_confirmation" && launch.token) {
                  const token = launch.token;
                  return <LaunchCard key={index} summary={launch.summary ?? ""} since={pending?.token === token ? Date.parse(pending.created_at) : launch.at} active={isPending(token, turn)} flagged={flaggedOf(launch) || (pending?.token === token && flaggedOf(pending))} onConfirm={() => onConfirmLaunch(token)} />;
                }
                if (launch.status === "expired") {
                  return (
                    <Note key={index}>
                      <span data-launch-end="expired">That request ran out after 30 minutes; nothing was queued. Ask again.</span>
                      {flaggedOf(launch) && (
                        <>
                          {" "}
                          <InjectionFlag />
                        </>
                      )}
                    </Note>
                  );
                }
                return (
                  <Note key={index}>
                    The research was not queued{capped(launch.summary) && ": today's owner-requested research launches are used up; more are possible after 00:00 UTC"}
                    {launch.summary && ". The server said: "}
                    {launch.summary && <Untrusted className="[overflow-wrap:anywhere]">{launch.summary}</Untrusted>}.
                    {flaggedOf(launch) && (
                      <>
                        {" "}
                        <InjectionFlag />
                      </>
                    )}
                  </Note>
                );
              })}
              {label && <Note action={UNSURE.includes(turn.end) || (turn.end === "cancelled" && !turn.ids) ? check : undefined}>{label}</Note>}
              {usage && (
                <p className="m-0 text-meta text-muted">
                  {tokens(usage.tokens_in)} tokens in, {tokens(usage.tokens_out)} out, {cost(usage.cost_usd)}
                  {usage.estimated && " (estimated: the reply was stopped part-way)"}
                  {typeof usage.month_remaining_usd === "number" && `; ${cost(usage.month_remaining_usd)} of this month's chat allowance left`}
                  <SawNotes ids={usage.memory_ids ?? []} />
                </p>
              )}
            </Reply>
          </div>
        );
      })}
      {pending && !shownByTurn && !(lastLive && isOpen(lastLive)) && (
        <LaunchCard summary={pending.summary} since={Date.parse(pending.created_at)} active flagged={flaggedOf(pending)} onConfirm={() => onConfirmLaunch(pending.token)} />
      )}
    </div>
  );
}
