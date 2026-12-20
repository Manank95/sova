import { ApiError } from "./client";

export interface ErrorExplanation {
  /** What failed, in the interface's voice. */
  title: string;
  /** How to fix it. May contain one `command` in backticks. */
  hint: string;
}

/** Turns a failed request into what happened and what to do about it. */
export function explainError(error: unknown, what: string): ErrorExplanation {
  if (!(error instanceof ApiError)) {
    return { title: `${what} could not be shown`, hint: error instanceof Error ? error.message : String(error) };
  }
  if (error.status === null) {
    return {
      title: "The Sova API is not reachable",
      hint: "Start it with `sova gateway`, then this page reloads on its own.",
    };
  }
  if (error.status === 401) {
    return {
      title: "The API needs a token",
      hint: "The gateway runs with SOVA_API_AUTH=token. Enter the token to continue.",
    };
  }
  if (error.status === 403) {
    return {
      title: `${what} is not part of your access`,
      hint: `The owner can grant it in Settings, Access. (${error.message})`,
    };
  }
  if (error.status === 404) {
    return {
      title: `${what} is missing from the running API`,
      hint: `${error.path} answered 404. Restart the gateway on the current code with \`sova gateway\`.`,
    };
  }
  return {
    title: `${what} failed to load`,
    hint: `${error.path} answered ${error.status}: ${error.message}. Run \`sova doctor\` to see what is down.`,
  };
}

export function isUnauthorized(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401;
}
