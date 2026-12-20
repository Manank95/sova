import { afterEach, describe, expect, it, vi } from "vitest";
import { parseChatEvent, streamChatMessage, type ChatStreamEvent } from "./chat";

const encoder = new TextEncoder();

/** A text/event-stream answer delivered in exactly these chunks. */
function chunked(chunks: readonly string[], status = 200): Response {
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      controller.close();
    },
  });
  return new Response(body, { status, headers: { "Content-Type": "text/event-stream" } });
}

const DONE = `event: done\ndata: ${JSON.stringify({ session_id: "s", user_message_id: "u", message_id: "a", status: "complete", stop_reason: "end_turn", agent_run_id: null })}\n\n`;

async function run(response: Response | (() => never)) {
  const fetchMock = vi.fn(async () => (typeof response === "function" ? response() : response));
  vi.stubGlobal("fetch", fetchMock);
  const events: ChatStreamEvent[] = [];
  const end = await streamChatMessage("s", { content: "hello" }, (event) => events.push(event), new AbortController().signal);
  return { end, events, fetchMock };
}

afterEach(() => vi.unstubAllGlobals());

describe("the chat message stream", () => {
  it("puts events back together across chunk boundaries, joins multi-line data and skips unknown events", async () => {
    const { end, events } = await run(
      chunked([
        "event: te",
        'xt\ndata: {"delta":"Hel"}\n\nevent: text\nda',
        'ta: {"delta":"lo"}\r\n\r\n',
        "event: mystery\ndata: {}\n\n: a comment\n\n",
        // One JSON value over two data lines.
        'event: text\ndata: {"delta":\ndata: " there"}\n\n',
        "event: text\ndata: not json\n\n",
        DONE,
      ]),
    );
    expect(events.map((event) => event.type)).toEqual(["text", "text", "text", "done"]);
    expect(events.flatMap((event) => (event.type === "text" ? [event.data.delta] : [])).join("")).toBe("Hello there");
    expect(end).toMatchObject({ kind: "done", done: { status: "complete", message_id: "a" } });
  });

  it("splits a multi-byte character across two chunks without breaking it", async () => {
    const bytes = encoder.encode('event: text\ndata: {"delta":"₹"}\n\n');
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(bytes.slice(0, 29));
        controller.enqueue(bytes.slice(29));
        controller.enqueue(encoder.encode(DONE));
        controller.close();
      },
    });
    const { events } = await run(new Response(body, { status: 200 }));
    expect(events[0]).toEqual({ type: "text", data: { delta: "₹" } });
  });

  it("reports a stream that ends without `done` as cut off, never as a success", async () => {
    const { end, events } = await run(chunked(['event: text\ndata: {"delta":"half an ans"}\n\n']));
    expect(events).toHaveLength(1);
    expect(end).toEqual({ kind: "cut" });
  });

  it("ignores anything after `done`", async () => {
    const { events } = await run(chunked([DONE, 'event: text\ndata: {"delta":"late"}\n\n']));
    expect(events.map((event) => event.type)).toEqual(["done"]);
  });

  it("returns a refusal before the stream with its status and the server's sentence", async () => {
    const refusal = new Response(JSON.stringify({ detail: "a reply is still being written in this conversation" }), { status: 409 });
    const { end, events } = await run(refusal);
    expect(events).toEqual([]);
    expect(end).toEqual({ kind: "refused", status: 409, detail: "a reply is still being written in this conversation" });
  });

  it("says when no answer came at all, and asks exactly once", async () => {
    const { end, fetchMock } = await run(() => {
      throw new TypeError("network down");
    });
    expect(end).toEqual({ kind: "unreachable" });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("sends the message as a POST with the event-stream accept header", async () => {
    const { fetchMock } = await run(chunked([DONE]));
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/v1/chat/sessions/s/messages");
    expect(init.method).toBe("POST");
    expect((init.headers as Record<string, string>).Accept).toBe("text/event-stream");
    expect(JSON.parse(String(init.body))).toEqual({ content: "hello" });
  });
});

describe("parseChatEvent", () => {
  it("knows the stream's events and nothing else", () => {
    expect(parseChatEvent({ event: "tool_call", data: '{"id":"t","name":"positions","tier":"read"}' })).toEqual({ type: "tool_call", data: { id: "t", name: "positions", tier: "read" } });
    expect(parseChatEvent({ event: "message", data: "{}" })).toBeNull();
    expect(parseChatEvent({ event: "text", data: "[1,2]" })).toBeNull();
  });
});

describe("the end of the stream", () => {
  it("stops reading once `done` has arrived, even if the connection stays open", async () => {
    let cancelled = false;
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(encoder.encode(DONE));
        // never closed: the server's connection lingers
      },
      cancel() {
        cancelled = true;
      },
    });
    const { end } = await run(new Response(body, { status: 200 }));
    expect(end).toMatchObject({ kind: "done" });
    expect(cancelled).toBe(true);
  });

  it("takes a final event that ends in a bare \\r\\r", async () => {
    const done = DONE.replace(/\n/g, "\r");
    const { end, events } = await run(chunked(['event: text\rdata: {"delta":"hi"}\r\r', done]));
    expect(events.map((event) => event.type)).toEqual(["text", "done"]);
    expect(end).toMatchObject({ kind: "done" });
  });
});
