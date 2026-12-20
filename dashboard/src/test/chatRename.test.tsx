import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";
import type { Me } from "../api/types";
import { MeContext } from "../shell/MeContext";
import { RenameSessionDialog, renameLockReason } from "../shell/chat/SessionControls";
import { ToastProvider } from "../ui";
import { CHAT_OWNER, chatApi, detail, openDock, SESSION } from "./chatFixtures";
import { guest, renderAt, stubApi, type Sent } from "./harness";

// Renaming a conversation (M7): PATCH /chat/sessions/{id} against a canned server only.

const PATH = "/api/v1/chat/sessions/s-1";
const patches = (sent: Sent[]) => sent.filter((request) => request.method === "PATCH" && request.path === PATH);
/** GET answers the stored conversation; PATCH answers what `rename` returns. */
const session = (rename: (sent: Sent) => unknown) => (sent: Sent) => (sent.method === "PATCH" ? rename(sent) : detail());
const listed = [{ ...SESSION }];

describe("renaming a conversation", () => {
  it("sends the trimmed name once and shows the title the server stored, in the header and the list", async () => {
    // The server cleans what it keeps: here it drops the control character and the padding.
    const sent = stubApi(CHAT_OWNER, chatApi({ "/api/v1/chat/sessions": listed, [PATH]: session(() => ({ ...SESSION, title: "Fed week notes" })) }));
    renderAt("/chat?session=s-1");
    const list = await screen.findByRole("region", { name: "Conversations" });
    fireEvent.click(await within(list).findByRole("button", { name: "Rename the conversation Why did call_follower last trade?" }));
    const dialog = await screen.findByRole("dialog", { name: "Rename this conversation" });
    const field = within(dialog).getByLabelText<HTMLInputElement>("Name");
    expect(field.value).toBe("Why did call_follower last trade?");
    // Unchanged: nothing to save yet.
    expect(within(dialog).getByRole<HTMLButtonElement>("button", { name: "Save name" }).disabled).toBe(true);
    fireEvent.change(field, { target: { value: "  Fed week\u0007 notes  " } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save name" }));
    await waitFor(() => expect(patches(sent)).toHaveLength(1));
    expect(patches(sent)[0]!.body).toEqual({ title: "Fed week\u0007 notes" });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Rename this conversation" })).toBeNull());
    // The server's title, not the typed one, and the toast says the two differ.
    expect(await within(list).findByText("Fed week notes")).toBeTruthy();
    expect(within(list).queryByText("Why did call_follower last trade?")).toBeNull();
    expect(screen.getByText(/^Conversation renamed to \u2068Fed week notes\u2069: the server kept this much of what you typed\.$/)).toBeTruthy();
    expect(patches(sent)).toHaveLength(1);
  });

  it("is offered in the dock's conversation menu", async () => {
    const sent = stubApi(CHAT_OWNER, chatApi({ "/api/v1/chat/sessions": listed, [PATH]: session((request) => ({ ...SESSION, title: (request.body as { title: string }).title })) }));
    const { queryClient } = renderAt("/settings/display");
    const dock = await openDock();
    // The dock opens on a new conversation; the stored one is chosen from its menu.
    fireEvent.pointerDown(within(dock).getByRole("button", { name: /^Conversation: / }), { button: 0, ctrlKey: false });
    fireEvent.click(await screen.findByRole("menuitem", { name: /Why did call_follower last trade\?/ }));
    await within(dock).findByRole("button", { name: "Conversation: Why did call_follower last trade?. Switch conversation" });
    fireEvent.pointerDown(within(dock).getByRole("button", { name: /^Conversation: / }), { button: 0, ctrlKey: false });
    fireEvent.click(await screen.findByRole("menuitem", { name: "Rename this conversation" }));
    const dialog = await screen.findByRole("dialog", { name: "Rename this conversation" });
    fireEvent.change(within(dialog).getByLabelText("Name"), { target: { value: "Rates" } });
    fireEvent.submit(within(dialog).getByLabelText("Name").closest("form")!);
    await waitFor(() => expect(patches(sent)).toHaveLength(1));
    expect(await within(dock).findByRole("button", { name: "Conversation: Rates. Switch conversation" })).toBeTruthy();
    expect(screen.getByText("Conversation renamed to \u2068Rates\u2069.")).toBeTruthy();
    expect(queryClient.isFetching()).toBeLessThanOrEqual(1);
  });

  it("does not send an empty or over-long name, and says what the limit is", async () => {
    const sent = stubApi(CHAT_OWNER, chatApi({ "/api/v1/chat/sessions": listed, [PATH]: session(() => SESSION) }));
    renderAt("/chat?session=s-1");
    fireEvent.click(await screen.findByRole("button", { name: /^Rename the conversation/ }));
    const dialog = await screen.findByRole("dialog", { name: "Rename this conversation" });
    const field = within(dialog).getByLabelText("Name");
    const save = within(dialog).getByRole<HTMLButtonElement>("button", { name: "Save name" });
    fireEvent.change(field, { target: { value: "   " } });
    expect(within(dialog).getByText("A name needs at least one character.")).toBeTruthy();
    expect(save.disabled).toBe(true);
    fireEvent.change(field, { target: { value: "x".repeat(123) } });
    expect(within(dialog).getByText("Too long by 3 characters; the limit is 120.")).toBeTruthy();
    expect(save.disabled).toBe(true);
    fireEvent.submit(field.closest("form")!);
    fireEvent.change(field, { target: { value: "x".repeat(120) } });
    expect(within(dialog).getByText("120 of 120 characters.")).toBeTruthy();
    expect(save.disabled).toBe(false);
    // Counted as the server counts, in code points: 120 emoji are 120 characters, not 240.
    fireEvent.change(field, { target: { value: "\u{1F989}".repeat(120) } });
    expect(within(dialog).getByText("120 of 120 characters.")).toBeTruthy();
    expect(save.disabled).toBe(false);
    fireEvent.change(field, { target: { value: "\u{1F989}".repeat(121) } });
    expect(within(dialog).getByText("Too long by 1 character; the limit is 120.")).toBeTruthy();
    expect(patches(sent)).toHaveLength(0);
  });

  it("keeps the dialog open and the old name when the server refuses, with the server's sentence as text", async () => {
    const sent = stubApi(CHAT_OWNER, chatApi({ "/api/v1/chat/sessions": listed, [PATH]: session(() => ({ status: 422, detail: "title is empty after cleaning <b>x</b>" })) }));
    renderAt("/chat?session=s-1");
    const list = await screen.findByRole("region", { name: "Conversations" });
    fireEvent.click(await within(list).findByRole("button", { name: /^Rename the conversation/ }));
    const dialog = await screen.findByRole("dialog", { name: "Rename this conversation" });
    fireEvent.change(within(dialog).getByLabelText("Name"), { target: { value: "\u0007" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save name" }));
    const alert = await within(dialog).findByRole("alert");
    expect(alert.textContent).toBe("The name was not accepted: after the server removes what it does not keep, it must be 1 to 120 characters. The server said: title is empty after cleaning <b>x</b>.");
    expect(alert.querySelector("b")).toBeNull();
    expect(patches(sent)).toHaveLength(1);
    expect(within(list).getByText("Why did call_follower last trade?")).toBeTruthy();
    // The button works again: a second try is the person's own press, never a retry.
    expect(within(dialog).getByRole<HTMLButtonElement>("button", { name: "Save name" }).disabled).toBe(false);
  });

  it("is off while previewing someone: the field's Save is disabled, the reason is shown, nothing is sent", async () => {
    // Chat as a whole is absent during a preview; the dialog holds the same lock on its own.
    const previewing: Me = { ...CHAT_OWNER, viewing_as: guest };
    const sent = stubApi(previewing, {});
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ToastProvider>
          <MeContext value={previewing}>
            <RenameSessionDialog session={SESSION} onClose={() => undefined} />
          </MeContext>
        </ToastProvider>
      </QueryClientProvider>,
    );
    const dialog = await screen.findByRole("dialog", { name: "Rename this conversation" });
    expect(within(dialog).getByRole("note").textContent).toBe(renameLockReason(true));
    fireEvent.change(within(dialog).getByLabelText("Name"), { target: { value: "Another name" } });
    expect(within(dialog).getByRole<HTMLButtonElement>("button", { name: "Save name" }).disabled).toBe(true);
    fireEvent.submit(within(dialog).getByLabelText("Name").closest("form")!);
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(sent.filter((request) => request.method !== "GET")).toHaveLength(0);
    expect(renameLockReason(false)).toBeNull();
  });
});
