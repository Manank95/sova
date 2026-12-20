import type { ChatErrorEvent, ChatUsage } from "../../api/types";
import { formatSpan } from "../../lib/format";
import type { Notice, TurnEnd } from "./store";

const said = (detail: string) => (detail ? ` The server said: ${detail}.` : "");

/** Milliseconds until the next UTC midnight, when the daily model budget starts again. */
function untilUtcMidnight(now: number): number {
  const next = new Date(now);
  next.setUTCHours(24, 0, 0, 0);
  return next.getTime() - now;
}

export type LimitCode = ChatUsage["reason_code"];

/**
 * Why chat cannot take a message, from the usage endpoint's `reason_code`. The owner hears
 * which budget ran out; a guest is told when chat is back (the system's spend is not theirs).
 * Null when the code names no limit (or is not known yet).
 */
export function limitWords(code: LimitCode | undefined, admin: boolean, now: number): string | null {
  const back = `at 00:00 UTC, in ${formatSpan(untilUtcMidnight(now))}`;
  if (code === "daily_budget") return admin ? `Today's model budget for all of Sova is used up. It starts again ${back}.` : `Chat is paused for today. It is available again ${back}.`;
  if (code === "monthly_allowance") return "This month's chat allowance is used up. The count starts again on the first of next month (UTC); the owner can raise the allowance in the plan.";
  if (code === "no_allowance") return "Chat is switched on for you but no monthly allowance is set. The owner sets it in the plan.";
  return null;
}

interface NoticeContext {
  now: number;
  /** `reason_code` of /chat/usage, re-read after the refusal. */
  code?: LimitCode;
  admin: boolean;
}

/** Why a message was refused before any reply, and what to do. Nothing was recorded. */
export function explainNotice(notice: Notice, { now, code, admin }: NoticeContext): string {
  const { status, detail } = notice;
  if (status === null) return "The Sova API did not answer, so the conversation could not be started and nothing was sent. Start it with `sova gateway`, then send again.";
  if (status === 409) {
    const where = /another chat/.test(detail) ? "in another conversation (one reply is written at a time)" : "in this conversation";
    return `A reply is still being written ${where}, so this message was not sent. Wait for it to finish or stop it, then send again.`;
  }
  if (status === 429) {
    const words = limitWords(code, admin, now);
    // Until the usage endpoint has said which limit it was, only that one was reached.
    if (!words) return `Not sent: a usage limit is reached.${admin ? said(detail) : ""}`;
    return `Not sent: ${words.charAt(0).toLowerCase()}${words.slice(1)}${admin && code !== "daily_budget" ? said(detail) : ""}`;
  }
  if (status === 503) return `Not sent: the model provider Sova is set to use cannot run tools, so chat cannot answer. Run \`sova check-llm\` in a terminal to see which provider is selected and what it supports.${said(detail)}`;
  if (status === 403) return `Not sent: chat is not available to this account right now (the plan does not include it, or another person is being previewed).${said(detail)}`;
  if (status === 404) return "Not sent: this conversation no longer exists; it may have been deleted in another tab. Start a new conversation.";
  if (status === 422) return `Not sent: the message was not accepted. It may be empty or longer than the limit.${said(detail)}`;
  return `Not sent: the server refused the message with status ${status}.${said(detail)}`;
}

/** An `error` event of the stream, in plain words. The server's sentence follows as text. */
export function explainStreamError(error: ChatErrorEvent): string {
  const more = error.message ? ` (${error.message})` : "";
  switch (error.code) {
    case "budget":
      return `Stopped: the model budget ran out while this reply was being written.${more}`;
    case "timeout":
      return `Stopped: the reply took longer than a turn is allowed.${more}`;
    case "max_tokens":
      return `The reply reached its length limit and ends here.${more}`;
    case "refusal":
      return `The model declined to answer this.${more}`;
    // The server's own sentence says what happened ("The model's reply was cut short.").
    case "stopped":
      return error.message || "The model stopped before finishing its reply.";
    case "provider":
      return error.message ? `The reply stopped: ${error.message}` : "The model provider failed while this reply was being written.";
    default:
      return `The reply stopped with an error.${more}`;
  }
}

/** The label under a reply that did not end as a complete answer; null when it did. */
export function endLabel(end: TurnEnd | "running" | "abandoned"): string | null {
  switch (end) {
    case "cancelled":
      return "Cancelled. What was written before the stop is kept.";
    case "error":
      return "This reply ended with an error and may be incomplete.";
    case "unconfirmed":
      return "Stopped reading; the server had not confirmed the stop. What is shown may differ from what was saved.";
    case "cut":
      return "The reply was cut off: the connection ended before the server finished it. What is shown may be incomplete.";
    case "unknown":
      return "No answer came back, so it is not known whether this message was received. It was not sent again.";
    case "stopping":
      return "Stopping";
    case "running":
      return "Still being written. It is not streamed to this view: the conversation is read again every 3 seconds until the reply is finished.";
    case "abandoned":
      return "This reply stopped responding before it finished. Send your message again.";
    default:
      return null;
  }
}

const usd = new Intl.NumberFormat(undefined, { style: "currency", currency: "USD", minimumFractionDigits: 2, maximumFractionDigits: 4 });
const usd2 = new Intl.NumberFormat(undefined, { style: "currency", currency: "USD", maximumFractionDigits: 2 });
const count = new Intl.NumberFormat();

/** Model cost: cents are too coarse for one turn, so small amounts keep four places. */
export const cost = (value: number): string => (value !== 0 && Math.abs(value) < 0.1 ? usd.format(value) : usd2.format(value));
export const tokens = (value: number): string => count.format(value);

/** The dock footer: the month against the allowance, and for the owner today's spend of all
 * of Sova against the daily budget (the server gives those figures to the owner only). */
export function usageWords(usage: ChatUsage): string {
  const allowance = usage.month_allowance_usd;
  const month = allowance === null || allowance === undefined ? `Chat this month ${cost(usage.month_spent_usd)}, no monthly limit` : `Chat this month ${cost(usage.month_spent_usd)} of ${cost(allowance)}`;
  const spent = usage.today_spent_usd;
  const budget = usage.daily_budget_usd;
  if (spent === null || spent === undefined) return `${month}.`;
  const today = budget ? `today ${cost(spent)} of the ${cost(budget)} daily budget (all of Sova)` : `today ${cost(spent)} (all of Sova, no daily budget)`;
  return `${month}; ${today}.`;
}
