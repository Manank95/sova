import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LaunchCard } from "./LaunchCard";

afterEach(() => vi.useRealTimers());

describe("the launch card", () => {
  it("turns its button off the moment the 30 minutes are up, without a re-render from outside", () => {
    vi.useFakeTimers();
    const onConfirm = vi.fn();
    render(<LaunchCard summary="research swarm on the event" since={Date.now() - 30 * 60_000 + 1500} active onConfirm={onConfirm} />);
    const button = screen.getByRole("button", { name: "Queue research" });
    act(() => vi.advanceTimersByTime(1000));
    expect(button).toHaveProperty("disabled", false);
    expect(screen.getByText(/This confirmation expires in \ds\./)).toBeTruthy();
    act(() => vi.advanceTimersByTime(2000));
    expect(button).toHaveProperty("disabled", true);
    expect(screen.getByText("This confirmation has expired; ask again to get a new one.")).toBeTruthy();
    fireEvent.click(button);
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("is gone once it is no longer waiting", () => {
    const { container } = render(<LaunchCard summary="x" since={Date.now()} active={false} onConfirm={() => undefined} />);
    expect(container.innerHTML).toBe("");
  });
});
