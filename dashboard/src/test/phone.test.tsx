import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { stillWriting } from "../shell/chat/Conversation";
import { DataTable, type Column } from "../ui";
import { CHAT_OWNER, chatApi, detail } from "./chatFixtures";
import { OWNER, renderAt, stubApi } from "./harness";
import { setViewport } from "./setup";

// The phone pass (M7): the chat dock as a modal under 1024 px, a long table on a phone, and
// a reply that is still being written somewhere else.

describe("the chat dock under 1024 px", () => {
  it("is a modal dialog: the shell behind it is inert until it is closed, and focus goes back", async () => {
    setViewport("phone");
    stubApi(CHAT_OWNER, chatApi());
    renderAt("/settings/display");
    await screen.findByRole("heading", { name: "Display" });
    const page = document.getElementById("page")!;
    expect(page.hasAttribute("inert")).toBe(false);
    // On a phone the dock opens from the tab bar.
    const tab = within(screen.getAllByRole("navigation", { name: "Main" }).at(-1)!).getByRole("button", { name: "Chat" });
    tab.focus();
    fireEvent.click(tab);
    const dock = await screen.findByRole("dialog", { name: "Chat" });
    expect(dock.getAttribute("aria-modal")).toBe("true");
    expect(page.hasAttribute("inert")).toBe(true);
    expect(screen.getByRole("link", { name: "Sova, go to the Desk", hidden: true }).closest("[inert]")).toBeTruthy();
    expect(tab.closest("[inert]")).toBeTruthy();
    // The dock itself is outside every inert wrapper, and holds the focus.
    expect(dock.closest("[inert]")).toBeNull();
    await waitFor(() => expect(document.activeElement).toBe(within(dock).getByRole("textbox", { name: "Message" })));

    fireEvent.keyDown(within(dock).getByRole("textbox", { name: "Message" }), { key: "Escape" });
    await waitFor(() => expect(page.hasAttribute("inert")).toBe(false));
    expect(screen.queryByRole("dialog", { name: "Chat" })).toBeNull();
    expect(document.activeElement).toBe(tab);
  });

  it("stays part of the page at desktop width: nothing behind it is inert", async () => {
    stubApi(CHAT_OWNER, chatApi());
    renderAt("/settings/display");
    fireEvent.click(await screen.findByRole("button", { name: "Open chat" }));
    const dock = await screen.findByRole("complementary", { name: "Chat" });
    expect(dock.getAttribute("aria-modal")).toBeNull();
    expect(document.getElementById("page")!.hasAttribute("inert")).toBe(false);
  });
});

describe("a long table on a phone", () => {
  interface Row {
    id: string;
    n: number;
  }
  const columns: Column<Row>[] = [
    { id: "id", header: "Name", primary: true, cell: (row) => row.id },
    { id: "n", header: "Value", primary: true, cell: (row) => row.n },
  ];
  const rows: Row[] = Array.from({ length: 130 }, (_, index) => ({ id: `row-${index + 1}`, n: index }));

  it("shows fifty cards and adds fifty at a time, saying how many are shown", () => {
    setViewport("phone");
    render(<DataTable label="Long" columns={columns} rows={rows} rowKey={(row) => row.id} />);
    const list = screen.getByRole("list", { name: "Long" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(50);
    expect(screen.getByText("50 of 130 shown")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Show 50 more" }));
    expect(within(list).getAllByRole("listitem")).toHaveLength(100);
    fireEvent.click(screen.getByRole("button", { name: "Show 30 more" }));
    expect(within(list).getAllByRole("listitem")).toHaveLength(130);
    expect(screen.queryByText(/shown$/)).toBeNull();
  });

  it("shows a short table whole, with no paging line", () => {
    setViewport("phone");
    render(<DataTable label="Short" columns={columns} rows={rows.slice(0, 50)} rowKey={(row) => row.id} />);
    expect(within(screen.getByRole("list", { name: "Short" })).getAllByRole("listitem")).toHaveLength(50);
    expect(screen.queryByRole("button", { name: /^Show \d+ more$/ })).toBeNull();
  });
});

describe("a reply still being written elsewhere", () => {
  const poll = { ...stillWriting };
  afterEach(() => Object.assign(stillWriting, poll));
  const user = { id: "m-1", role: "user" as const, content: "How is the book?", status: "complete" as const, created_at: "2026-12-20T09:00:00Z", refs: [], tool_calls: [], alive: false };
  // `alive` is the server's word on a running reply (the rule its own sweep uses).
  const reply = (status: "running" | "complete", content: string, alive = status === "running") => ({ id: "m-2", role: "assistant" as const, content, status, created_at: "2026-12-20T09:00:01Z", refs: [], tool_calls: [], alive });

  it("says so, re-reads the conversation by itself until the reply is closed, then shows it", async () => {
    stillWriting.pollMs = 30;
    let reads = 0;
    const session = () => {
      reads += 1;
      return detail({ items: reads < 3 ? [user, reply("running", "")] : [user, reply("complete", "Flat on the day.")] });
    };
    const sent = stubApi(CHAT_OWNER, chatApi({ "/api/v1/chat/sessions": [{ ...detail(), messages: 2 }], "/api/v1/chat/sessions/s-1": session }));
    renderAt("/chat?session=s-1");
    const conversation = await screen.findByRole("region", { name: "Conversation" });
    expect(await within(conversation).findByText(/^Still being written\. It is not streamed to this view/)).toBeTruthy();
    expect(conversation.querySelector("[data-writing-elsewhere]")!.textContent).toBe("A reply to this conversation is still being written. A message sent now is refused until it finishes; what you typed is handed back.");
    expect(within(conversation).getByRole("article", { name: "Reply" }).getAttribute("aria-busy")).toBe("true");
    // No press: the view reads again on its own, and nothing but reads is sent.
    expect(await within(conversation).findByText("Flat on the day.")).toBeTruthy();
    await waitFor(() => expect(conversation.querySelector("[data-still-writing]")).toBeNull());
    expect(conversation.querySelector("[data-writing-elsewhere]")).toBeNull();
    expect(sent.every((request) => request.method === "GET")).toBe(true);
    const after = reads;
    await new Promise((resolve) => setTimeout(resolve, 120));
    expect(reads).toBe(after);
  });

  it("re-reads only while the dock shows the conversation: a closed dock asks for nothing", async () => {
    stillWriting.pollMs = 20;
    let reads = 0;
    const session = () => {
      reads += 1;
      return detail({ items: [user, reply("running", "")] });
    };
    stubApi(CHAT_OWNER, chatApi({ "/api/v1/chat/sessions": [{ ...detail(), messages: 2 }], "/api/v1/chat/sessions/s-1": session }));
    renderAt("/settings/display");
    fireEvent.click(await screen.findByRole("button", { name: "Open chat" }));
    const dock = await screen.findByRole("complementary", { name: "Chat" });
    fireEvent.pointerDown(within(dock).getByRole("button", { name: /^Conversation: / }), { button: 0, ctrlKey: false });
    fireEvent.click(await screen.findByRole("menuitem", { name: /Why did call_follower last trade\?/ }));
    await within(dock).findByText(/^Still being written\./);
    await waitFor(() => expect(reads).toBeGreaterThan(3));
    fireEvent.click(within(dock).getByRole("button", { name: "Close chat" }));
    await new Promise((resolve) => setTimeout(resolve, 60));
    const closed = reads;
    await new Promise((resolve) => setTimeout(resolve, 150));
    expect(reads).toBe(closed);
    // Opened again: it reads at once and goes on.
    fireEvent.click(screen.getByRole("button", { name: "Open chat" }));
    await waitFor(() => expect(reads).toBeGreaterThan(closed + 1));
  });

  it("shows a running reply the server no longer counts as alive as stopped, and does not re-read it", async () => {
    stillWriting.pollMs = 20;
    let reads = 0;
    const session = () => {
      reads += 1;
      return detail({ items: [user, reply("running", "Half an ans", false)] });
    };
    stubApi(CHAT_OWNER, chatApi({ "/api/v1/chat/sessions": [{ ...detail(), messages: 2 }], "/api/v1/chat/sessions/s-1": session }));
    renderAt("/chat?session=s-1");
    const conversation = await screen.findByRole("region", { name: "Conversation" });
    const stopped = await waitFor(() => {
      const node = conversation.querySelector("[data-abandoned]");
      expect(node).toBeTruthy();
      return node!;
    });
    expect(stopped.textContent).toBe("This reply stopped responding before it finished. Send your message again.");
    expect(within(conversation).getByText("Half an ans")).toBeTruthy();
    // Not "still writing": no busy reply, no notice above the composer, no button to re-read, no polling.
    expect(within(conversation).getByRole("article", { name: "Reply" }).getAttribute("aria-busy")).toBe("false");
    expect(conversation.querySelector("[data-still-writing]")).toBeNull();
    expect(conversation.querySelector("[data-writing-elsewhere]")).toBeNull();
    expect(within(conversation).queryByRole("button", { name: "Read it now" })).toBeNull();
    await new Promise((resolve) => setTimeout(resolve, 150));
    expect(reads).toBe(1);
  });
});

describe("search on a phone", () => {
  it("has a button that closes it: there is no Esc key and no page beside the sheet", async () => {
    setViewport("phone");
    stubApi(OWNER, {});
    renderAt("/settings/display");
    fireEvent.click(await screen.findByRole("button", { name: "Search and commands" }));
    fireEvent.click(await screen.findByRole("button", { name: "Close search" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});
