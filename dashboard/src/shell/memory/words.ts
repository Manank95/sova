import type { MemoryKind, MemoryOut, MemoryScope, MemoryStatus } from "../../api/types";

export const KINDS: readonly { value: MemoryKind; label: string; plural: string; hint: string }[] = [
  { value: "preference", label: "Preference", plural: "Preferences", hint: "how you want things done" },
  { value: "decision", label: "Decision", plural: "Decisions", hint: "something you have settled" },
  { value: "correction", label: "Correction", plural: "Corrections", hint: "where an agent had it wrong" },
  { value: "fact", label: "Fact", plural: "Facts", hint: "something agents should know" },
];

export const kindLabel = (kind: MemoryKind): string => KINDS.find((k) => k.value === kind)?.label ?? kind;

export const STATUS: Record<MemoryStatus, string> = {
  proposed: "Waiting for you",
  active: "In force",
  superseded: "Replaced",
  deleted: "Deleted",
  rejected: "Rejected",
};

/** The longest note the server keeps (`memories.text`, varchar 500). */
export const MAX_TEXT = 500;
export const MIN_TEXT = 3;

/**
 * What a screen reader is told about the room left in a note: nothing while there is plenty,
 * then one sentence each time a threshold is passed (50, 20, 10, none), so typing is not
 * answered with a count on every keystroke.
 */
export function countAnnouncement(text: string): string {
  const left = MAX_TEXT - text.length;
  if (left <= 0) return "No characters left.";
  const step = [10, 20, 50].find((limit) => left <= limit);
  return step ? `${step} characters or fewer left.` : "";
}

/** The scope a form should hold: `scope` when the caller was given it (or the list is not
 * known yet), else the first scope the caller was given. */
export function allowedScope(scope: string, scopes: readonly MemoryScope[] | undefined): string {
  if (!scopes || scopes.length === 0 || scopes.some((item) => item.key === scope)) return scope;
  return scopes[0]!.key;
}

/** The scopes as select options, in the server's order; `all` first. */
export function scopeOptions(scopes: readonly MemoryScope[] | undefined, current?: string): { value: string; label: string }[] {
  // The server's list is per caller (a non-owner is given `chat` only): once it is known,
  // nothing outside it is offered. Until then the current scope stands alone.
  if (scopes && scopes.length > 0) return scopes.map((scope) => ({ value: scope.key, label: scope.key === "all" ? "Every agent" : scope.label }));
  const only = current ?? "chat";
  return [{ value: only, label: only === "all" ? "Every agent" : only === "chat" ? "Chat" : only }];
}

/** Who wrote a note and through which door, in our words. */
export function origin(note: MemoryOut): string {
  if (note.created_by_kind === "agent") {
    if (note.created_via === "chat") return "Proposed by the assistant in chat";
    if (note.created_via === "mcp") return "Proposed by an MCP client (sova mcp)";
    return `Proposed by an agent (${note.created_via})`;
  }
  if (note.created_via === "review") return "Your edit of a proposed note";
  return note.supersedes_id ? "Your edit of an earlier note" : "Written by you";
}

/** What the dialog must say when the note changed while it was open; null when it did not. */
export function changedSince(opened: MemoryOut, live: MemoryOut | null): string | null {
  if (!live) return "This note is no longer listed.";
  if (live.status !== opened.status) return `This note is now ${STATUS[live.status].toLowerCase()}.`;
  if (live.refused && !opened.refused) return "The content rule refuses this note now.";
  return null;
}

/** The agents that read a note for `all` besides chat, and whose calls are scored. */
const SCORED = "the research synthesizer, the theme analyst and the strategies that ask a model";

/** Who a note for `scope` reaches, in words, for the form and the dialogs (S2: `all` and a
 * named agent reach calls that are scored, so the choice is spelt out). */
export function reach(scope: string, scopes: readonly MemoryScope[] | undefined): string {
  if (scope === "chat") return "Read by the dashboard chat only.";
  if (scope === "all") return `Read by the chat and also by ${SCORED}: their calls are scored, and a call made with this note is marked on Calls.`;
  const label = scopes?.find((item) => item.key === scope)?.label ?? scope;
  return `Read by the ${label} only: its calls are scored, and a call made with this note is marked on Calls.`;
}
