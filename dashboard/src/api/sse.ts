/** One server-sent event. `event` is "message" when the stream names none. */
export interface SseEvent {
  event: string;
  data: string;
}

/**
 * Incremental parser for a text/event-stream body read with fetch (EventSource cannot send the
 * bearer token or X-Sova-View-As). Feed it decoded chunks in any split; it returns the events
 * completed by that chunk. Comment lines and unknown fields are ignored. Pass `last` with the
 * final chunk: a lone "\r" at the very end is then a line end, not half of "\r\n".
 */
export function createSseParser(): (chunk: string, last?: boolean) => SseEvent[] {
  let buffer = "";
  let event = "";
  let data: string[] = [];

  return (chunk, last = false) => {
    buffer += chunk;
    const out: SseEvent[] = [];
    for (;;) {
      const end = buffer.search(/\r\n|\n|\r/);
      if (end === -1) break;
      // A lone "\r" at the very end may be the first half of "\r\n": wait for more.
      if (buffer[end] === "\r" && end === buffer.length - 1 && !last) break;
      const line = buffer.slice(0, end);
      buffer = buffer.slice(end + (buffer.startsWith("\r\n", end) ? 2 : 1));

      if (line === "") {
        if (data.length > 0) out.push({ event: event || "message", data: data.join("\n") });
        event = "";
        data = [];
        continue;
      }
      if (line.startsWith(":")) continue;
      const colon = line.indexOf(":");
      const field = colon === -1 ? line : line.slice(0, colon);
      const value = colon === -1 ? "" : line.slice(colon + 1).replace(/^ /, "");
      if (field === "event") event = value;
      else if (field === "data") data.push(value);
    }
    return out;
  };
}
