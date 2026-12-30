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
      hint: `The owner can grant it by running \`sova users access\` in a terminal. (${error.message})`,
    };
  }
  if (error.status === 404) {
    return {
      title: `${what} is missing from the running API`,
      hint: `${error.path} answered 404. Restart the gateway on the current code with \`sova gateway\`.`,
    };
  }
  if (error.status === 400 || error.status === 422) {
    // Not an outage: the request itself was refused. The server's sentence is quoted as text.
    return {
      title: `${what}: this link or filter is not valid`,
      hint: `The server did not accept the request and said: "${error.message}". Nothing is wrong with Sova; change or clear the filter, or go back to the list.`,
    };
  }
  if (error.status === 503) {
    // The server is up and said why it could not answer (a read cut off by its time limit,
    // a book that cannot be valued): its sentence is shown, and trying again is the remedy.
    return {
      title: `${what} could not be read just now`,
      hint: `The server said: "${error.message.replace(/^manual: /, "")}". Nothing is broken on this screen; try again in a moment.`,
    };
  }
  return {
    title: `${what} failed to load`,
    hint: `${error.path} answered ${error.status}: ${error.message}. Run \`sova doctor\` to see what is down.`,
  };
}

/** A request the server refused as malformed (a bad filter value, a broken link). */
export function isInvalidRequest(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 400 || error.status === 422);
}

export function isUnauthorized(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401;
}
