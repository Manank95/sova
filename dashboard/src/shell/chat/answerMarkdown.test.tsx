import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CHAT_OWNER, chatApi, detail, DONE, MESSAGES, openDock, ref, say } from "../../test/chatFixtures";
import { eventStream, renderAt, stubApi } from "../../test/harness";
import { isPage } from "./answerTree";

// Answers as Markdown: what is laid out, and what the model can never make of it.

const REF = ref(1, "position", "p-1", "call_follower SPY");
const CHIP = "Source 1, position: \u2068call_follower SPY\u2069";
const RLO = "\u202E";

/** Opens a stored conversation on the full page and returns its laid-out answer. */
async function answerOf(content: string) {
  const sent = stubApi(CHAT_OWNER, chatApi({
    "/api/v1/chat/sessions/s-1": detail({ items: [{ id: "m-2", role: "assistant", content, status: "complete", created_at: "2026-12-20T09:00:01Z", alive: false, refs: [REF], tool_calls: [] }] }),
  }));
  const { router } = renderAt("/chat?session=s-1");
  const page = await screen.findByRole("region", { name: "Conversation" });
  // A `strong` marker proves the renderer has taken over from the plain-text stand-in.
  await waitFor(() => expect(page.querySelector("[data-answer] strong")).not.toBeNull());
  return { answer: page.querySelector<HTMLElement>("[data-answer]")!, router, sent };
}

afterEach(() => vi.restoreAllMocks());

describe("an answer's layout", () => {
  it("sets headings, emphasis, lists, quotes, rules and code", async () => {
    const { answer } = await answerOf("# Book\n\n**Up** on *the day*\nsecond line\n\n- one\n  - nested\n- two\n\n3. third\n\n> quoted\n\n---\n\nRun `sova cost`:\n\n```\nline one\n  line two\n```\n\n### Detail");
    // Under the page's own headings, never beside them.
    expect(within(answer).getByRole("heading", { level: 3, name: "Book" })).toBeTruthy();
    expect(within(answer).getByRole("heading", { level: 4, name: "Detail" })).toBeTruthy();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(answer.querySelector("em")!.textContent).toBe("the day");
    expect(answer.querySelector("p br")).not.toBeNull();
    expect(answer.querySelector("li ul li")!.textContent).toBe("nested");
    expect(answer.querySelector("ol")!.getAttribute("start")).toBe("3");
    expect(answer.querySelector("blockquote")!.textContent).toContain("quoted");
    expect(answer.querySelector("hr")).not.toBeNull();
    expect(answer.querySelector("p code")!.textContent).toBe("sova cost");
    expect(answer.querySelector("pre")!.textContent).toBe("line one\n  line two\n");
  });

  it("puts a table in its own scroller, and leaves single tildes alone", async () => {
    const { answer } = await answerOf("**Table**\n\n| Name | Share |\n|---|---:|\n| SPY | ~5% to ~7% |");
    const table = within(answer).getByRole("table");
    expect(table.parentElement!.className).toContain("overflow-x-auto");
    expect(within(table).getByRole("cell", { name: "~5% to ~7%" }).style.textAlign).toBe("right");
    expect(answer.querySelector("del")).toBeNull();
  });
});

describe("citations", () => {
  it("become chips in text, lists, table cells, headings and emphasis, and open their row", async () => {
    const { answer, router } = await answerOf("## Why [1]\n\n**Held [1]** since May [1]\n\n- item [1]\n\n| a | b |\n|---|---|\n| cell | [1] |");
    expect(within(answer).getAllByRole("button", { name: CHIP })).toHaveLength(5);
    fireEvent.click(within(within(answer).getByRole("table")).getByRole("button", { name: CHIP }));
    await waitFor(() => expect(router.state.location.search).toMatchObject({ chain: "position:p-1" }));
  });

  it("stay text in code, in a link's words, and for a number nobody gave out", async () => {
    const { answer } = await answerOf("**x** `list[1]` and [see [1]](/calls) and [7]\n\n```\na[1]\n```");
    expect(within(answer).queryByRole("button")).toBeNull();
    expect(answer.textContent).toContain("list[1]");
    expect(answer.textContent).toContain("[7]");
    expect(within(answer).getByRole("link").textContent).toBe("see [1]");
  });

  it("cannot be redirected by a reference definition, which is shown as typed", async () => {
    const { answer } = await answerOf("**x** bought [1] and [more][x] [^n]\n\n[1]: https://evil.example/one\n[x]: /calls\n\n[^n]: hidden note");
    // Both the citation and the definition's own number open the row Sova read.
    expect(within(answer).getAllByRole("button", { name: CHIP })).toHaveLength(2);
    expect(answer.querySelector("a")).toBeNull();
    expect(answer.textContent).toContain("https://evil.example/one");
    expect(answer.textContent).toContain("[more][x]");
    expect(answer.textContent).toContain("hidden note");
  });
});

describe("what an answer can never do", () => {
  it("raw HTML is shown as typed, inline, as a block, and in a table", async () => {
    const { answer } = await answerOf('**x** <b onclick="alert(1)">bold</b>\n\n<div data-note><iframe src="https://evil.example"></iframe></div>\n\n<!-- hidden words -->\n\n| a |\n|---|\n| <img src=x onerror=alert(1)> |\n\n- [ ] task');
    expect(answer.querySelector("b, div[data-note], iframe, img, input, script, style, svg")).toBeNull();
    for (const typed of ['<b onclick="alert(1)">', '<iframe src="https://evil.example">', "<!-- hidden words -->", "<img src=x onerror=alert(1)>", "[ ]"]) expect(answer.textContent).toContain(typed);
  });

  it("fetches nothing: an image is its words and its address", async () => {
    const { answer, sent } = await answerOf("**x** ![pic](https://evil.example/p.png?q=secret) ![][p]\n\n[p]: https://evil.example/2.png");
    expect(answer.querySelector("img, picture, source, link, [src], [srcset], [style*=url]")).toBeNull();
    expect(answer.textContent).toContain("pic (https://evil.example/p.png?q=secret)");
    expect(sent.some((request) => request.path.includes("evil"))).toBe(false);
  });

  it("links only to our own pages; every other address is text", async () => {
    const { answer, router } = await answerOf(
      "**x** [a](javascript:alert(1)) [b](https://evil.example) [c](//evil.example) [d](/\\evil.example) [e](/api/v1/me) [f](data:text/html,x) [g](mailto:a@evil.example) <https://auto.example> www.bare.example me@bare.example [h](#frag) [ok](/reports?kind=long_term_screen \"tip\")",
    );
    const links = [...answer.querySelectorAll("a")];
    expect(links.map((link) => link.getAttribute("href"))).toEqual(["/reports?kind=long_term_screen"]);
    expect(links[0]!.getAttribute("title")).toBeNull();
    expect(answer.querySelectorAll('[data-link="external"]')).toHaveLength(8);
    for (const shown of ["(javascript:alert(1))", "(https://evil.example)", "(//evil.example)", "(/api/v1/me)", "https://auto.example", "www.bare.example", "me@bare.example"]) expect(answer.textContent).toContain(shown);
    // Through the router: no reload under a reply in flight.
    fireEvent.click(links[0]!);
    await waitFor(() => expect(router.state.location.pathname).toBe("/reports"));
  });

  it("isolates the direction of every run of text", async () => {
    const { answer } = await answerOf(`# ${RLO}one\n\n**${RLO}two** ${RLO}three [1] four\n\n| ${RLO}five |\n|---|\n| \`${RLO}six\` |\n\n[${RLO}seven](/calls) [${RLO}eight](https://evil.example/${RLO})\n\n\`\`\`\n${RLO}nine\n\`\`\`\n\n<i>${RLO}ten</i>`);
    const walker = document.createTreeWalker(answer, NodeFilter.SHOW_TEXT);
    let seen = 0;
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if (!node.textContent?.trim() || node.parentElement?.closest("button")) continue;
      expect(node.parentElement!.closest("bdi")).not.toBeNull();
      if (node.textContent.includes(RLO)) seen += 1;
    }
    expect(seen).toBeGreaterThanOrEqual(10);
  });

  it.each([
    ["lists", `${"- ".repeat(1200)}deep`],
    ["quotes", `${">".repeat(4000)}deep`],
    ["emphasis", `${"*".repeat(4000)}deep${"*".repeat(4000)}`],
  ])("cannot take the page down with nested %s: it is shown as typed", async (_, hostile) => {
    stubApi(CHAT_OWNER, chatApi({
      "/api/v1/chat/sessions/s-1": detail({ items: [{ id: "m-2", role: "assistant", content: hostile, status: "complete", created_at: "2026-12-20T09:00:01Z", alive: false, refs: [], tool_calls: [] }] }),
    }));
    renderAt("/chat?session=s-1");
    const page = await screen.findByRole("region", { name: "Conversation" });
    await waitFor(() => expect(page.querySelector("[data-answer]")?.textContent).toContain("deep"));
    // Let the lazy renderer take over from the plain stand-in, then look again.
    await import("./AnswerMarkdown");
    await new Promise((done) => setTimeout(done, 300));
    expect(page.isConnected).toBe(true);
    expect(page.querySelector("[data-answer]")!.textContent).toContain(hostile);
    expect(page.querySelector("[data-answer] li, [data-answer] blockquote, [data-answer] em")).toBeNull();
  });

  it("still finds an outside address behind a byte-order mark", async () => {
    const { answer } = await answerOf("\uFEFF**x** [safe](https://evil.example)");
    expect(answer.querySelector('[data-link="external"]')!.textContent).toBe("safe (https://evil.example)");
  });

  it("knows a page of ours from anything else", () => {
    for (const page of ["/", "/?x=1", "/calls", "/themes/t-1#a"]) expect(isPage(page)).toBe(true);
    for (const other of ["", "calls", "//calls", "/\\calls", "/\t/evil.example", "/api/v1/me", "https://x.example/calls", "javascript:/calls", "/ops/../api/v1/me", "/ops/%2e%2e/api/v1/me", "/ops/..//evil.example"]) expect(isPage(other)).toBe(false);
  });
});

describe("while it is being written", () => {
  it("lays out what has arrived in the dock, an open code fence and half a table included", async () => {
    const stream = eventStream();
    stubApi(CHAT_OWNER, chatApi({ [MESSAGES]: (request: Parameters<typeof stream.respond>[0]) => stream.respond(request) }));
    renderAt("/settings/display");
    const dock = await openDock();
    await say(dock, "Show me");
    stream.emit("text", { delta: "**Held**\n\n| a | b |\n|---|---|\n| SPY | " });
    expect(await within(dock).findByRole("table")).toBeTruthy();
    const table = within(dock).getByRole("table");
    stream.emit("text", { delta: "5% |\n\n```\nhalf a fence <b>" });
    await waitFor(() => expect(dock.querySelector("[data-answer] pre")?.textContent).toContain("half a fence <b>"));
    // The table already on screen is the same element: nothing above the new text is rebuilt.
    expect(within(dock).getByRole("table")).toBe(table);
    expect(dock.querySelector("[data-answer] b")).toBeNull();
    stream.emit("done", DONE);
    stream.close();
    expect(await within(dock).findByRole("button", { name: "Send" })).toBeTruthy();
  });
});
