import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import { ConfirmDialog, GuardedDialog } from "./Dialog";

const type = (label: RegExp | string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });

describe("ConfirmDialog", () => {
  it("needs a reason, and a retry in the same dialog carries the same attempt key", async () => {
    const attempts: string[] = [];
    const onConfirm = vi.fn(async (_reason: string, attemptKey: string) => {
      attempts.push(attemptKey);
      if (attempts.length === 1) throw new Error("No answer from the API");
    });
    const onOpenChange = vi.fn();
    render(<ConfirmDialog open onOpenChange={onOpenChange} title="Pause call_follower" description="It stops deciding." confirmLabel="Pause strategy" onConfirm={onConfirm} />);
    const button = screen.getByRole("button", { name: "Pause strategy" });
    expect(button).toHaveProperty("disabled", true);

    type("Reason", "earnings week");
    fireEvent.click(button);
    expect((await screen.findByRole("alert")).textContent).toContain("No answer from the API");
    expect(onOpenChange).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Pause strategy" }));
    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
    expect(attempts).toHaveLength(2);
    expect(attempts[0]).toBe(attempts[1]);
    expect(attempts[0]).toMatch(/^[0-9a-f-]{36}$/);
    expect(onConfirm).toHaveBeenLastCalledWith("earnings week", attempts[0]);
  });
});

describe("GuardedDialog", () => {
  it("says it changes a safety limit and cannot submit until the key is typed exactly", async () => {
    const onConfirm = vi.fn(async () => undefined);
    render(<GuardedDialog open onOpenChange={() => undefined} title="Change max_position_pct" description="The largest single position." confirmLabel="Change limit" typeToConfirm="max_position_pct" onConfirm={onConfirm} />);
    expect(screen.getByText("This changes a safety limit.")).toBeTruthy();
    const button = screen.getByRole("button", { name: "Change limit" });

    type("Reason", "tighter for the holidays");
    expect(button).toHaveProperty("disabled", true);
    type(/to confirm/, "max_position");
    expect(button).toHaveProperty("disabled", true);
    fireEvent.submit(button.closest("form")!);
    expect(onConfirm).not.toHaveBeenCalled();

    type(/to confirm/, "max_position_pct");
    expect(button).toHaveProperty("disabled", false);
    fireEvent.click(button);
    await waitFor(() => expect(onConfirm).toHaveBeenCalledTimes(1));
  });
});

function Harness({ onConfirm, guarded = false, stale }: { onConfirm: (reason: string, key: string) => Promise<unknown>; guarded?: boolean; stale?: string }) {
  const [open, setOpen] = useState(false);
  const common = { open: true, onOpenChange: setOpen, title: "Change it", description: "What happens.", confirmLabel: "Do it", stale, onConfirm };
  return (
    <main id="page">
      <h1>Portfolio</h1>
      <button type="button" onClick={() => setOpen(true)}>
        Open it
      </button>
      {open && !guarded && <ConfirmDialog {...common} />}
      {open && guarded && (
        <GuardedDialog {...common} typeToConfirm="the_key">
          <input aria-label="New value" />
        </GuardedDialog>
      )}
    </main>
  );
}

describe("a dialog's attempt key, closing and focus", () => {
  it("makes a new attempt key each time it is opened", async () => {
    const keys: string[] = [];
    render(<Harness onConfirm={async (_reason, key) => void keys.push(key)} />);
    for (const _ of [1, 2]) {
      fireEvent.click(screen.getByRole("button", { name: "Open it" }));
      type("Reason", "because");
      fireEvent.click(screen.getByRole("button", { name: "Do it" }));
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    }
    expect(keys).toHaveLength(2);
    expect(keys[0]).not.toBe(keys[1]);
  });

  it("cannot be closed by Cancel, Escape or the close button while the request is in flight", async () => {
    let finish: () => void = () => undefined;
    render(<Harness onConfirm={() => new Promise<void>((resolve) => (finish = resolve))} />);
    fireEvent.click(screen.getByRole("button", { name: "Open it" }));
    type("Reason", "because");
    fireEvent.click(screen.getByRole("button", { name: "Do it" }));
    const dialog = await screen.findByRole("dialog");
    // It keeps the focus while it waits, and ignores presses.
    expect(screen.getByRole("button", { name: "Working" }).getAttribute("aria-disabled")).toBe("true");
    expect(screen.getByRole("button", { name: "Cancel" })).toHaveProperty("disabled", true);
    expect(screen.getByRole("button", { name: "Close" })).toHaveProperty("disabled", true);
    fireEvent.keyDown(dialog, { key: "Escape" });
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.getByRole("dialog")).toBeTruthy();
    finish();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("does not call its own change someone else's while it shows the tick", async () => {
    const props = { open: true, onOpenChange: () => undefined, title: "Pause", description: "", confirmLabel: "Do it" };
    const { rerender } = render(<ConfirmDialog {...props} onConfirm={async () => undefined} />);
    type("Reason", "because");
    fireEvent.click(screen.getByRole("button", { name: "Do it" }));
    await screen.findByRole("button", { name: "Done" });
    rerender(<ConfirmDialog {...props} onConfirm={async () => undefined} stale="It is paused now." />);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("locks the fields after an attempt with no answer, so the retry is the same request", async () => {
    const sent: string[] = [];
    const lost = Object.assign(new Error("No answer from the API"), { uncertain: true });
    const onConfirm = vi.fn(async (reason: string, _attemptKey: string) => {
      sent.push(reason);
      if (sent.length === 1) throw lost;
    });
    render(<Harness onConfirm={onConfirm} />);
    fireEvent.click(screen.getByRole("button", { name: "Open it" }));
    type("Reason", "because");
    fireEvent.click(screen.getByRole("button", { name: "Do it" }));
    expect(await screen.findByText(/fields are locked so that trying again sends exactly the same request/)).toBeTruthy();
    expect(screen.getByLabelText("Reason").closest("fieldset")).toHaveProperty("disabled", true);
    fireEvent.click(screen.getByRole("button", { name: "Do it" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(sent).toEqual(["because", "because"]);
    expect(onConfirm.mock.calls[0]![1]).toBe(onConfirm.mock.calls[1]![1]);
  });

  it("does not lock the fields after a refusal, which changed nothing", async () => {
    render(<Harness onConfirm={async () => Promise.reject(new Error("Nothing was changed"))} />);
    fireEvent.click(screen.getByRole("button", { name: "Open it" }));
    type("Reason", "because");
    fireEvent.click(screen.getByRole("button", { name: "Do it" }));
    await screen.findByRole("alert");
    expect(screen.getByLabelText("Reason").closest("fieldset")).toHaveProperty("disabled", false);
  });

  it("starts at the reason, and gives focus back to what opened it", async () => {
    render(<Harness onConfirm={async () => undefined} />);
    const opener = screen.getByRole("button", { name: "Open it" });
    opener.focus();
    fireEvent.click(opener);
    await waitFor(() => expect(document.activeElement).toBe(screen.getByLabelText("Reason")));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(document.activeElement).toBe(opener));
  });

  it("starts a guarded dialog at its first field, and falls back to the page heading when the opener is gone", async () => {
    render(<Harness guarded onConfirm={async () => undefined} />);
    const opener = screen.getByRole("button", { name: "Open it" });
    opener.focus();
    fireEvent.click(opener);
    await waitFor(() => expect(document.activeElement).toBe(screen.getByLabelText("New value")));
    opener.remove();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Portfolio" })));
  });

  it("says when what it showed has changed, and will not submit until reopened", () => {
    render(<Harness guarded stale="Now: maximum 40%." onConfirm={async () => undefined} />);
    fireEvent.click(screen.getByRole("button", { name: "Open it" }));
    type("Reason", "because");
    type(/to confirm/, "the_key");
    expect(screen.getByRole("alert").textContent).toContain("This changed since you opened the dialog. Now: maximum 40%.");
    expect(screen.getByRole("button", { name: "Do it" })).toHaveProperty("disabled", true);
  });
});
