import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import Markdown from "./Markdown";

const SOURCE = `# Call follower

Follows each **scored** call. See [the plan](https://example.test/plan) and [a trap](javascript:alert(1)).

<script>window.pwned = true</script>
<img src="x" onerror="window.pwned = true">
<div onclick="window.pwned = true">raw block</div>

| Rule | Value |
|---|---|
| Size | 5% |
`;

describe("Markdown", () => {
  it("renders Markdown, drops raw HTML and scripts, and makes links safe", () => {
    const { container } = render(<Markdown source={SOURCE} />);
    expect(screen.getByRole("heading", { name: "Call follower" })).toBeTruthy();
    expect(screen.getByText("scored").tagName).toBe("STRONG");
    expect(screen.getByRole("table")).toBeTruthy();

    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("[onclick], [onerror]")).toBeNull();
    expect(container.textContent).not.toContain("raw block");
    expect((window as unknown as { pwned?: boolean }).pwned).toBeUndefined();

    // An address that leaves this site is text, with the address written out beside it.
    expect(screen.queryByRole("link", { name: "the plan" })).toBeNull();
    expect(screen.getByText("the plan").closest("[data-link]")!.textContent).toBe("the plan (https://example.test/plan)");
    expect(screen.getByText("a trap").closest("a")).toBeNull();
    expect(container.querySelector("a")).toBeNull();
  });

  it("makes no live link out of fetched text, in any of the forms Markdown and GFM offer", () => {
    const forms = [
      "bare https://evil.example.test/a?b=1 in a sentence",
      "bare www.evil.example.test/path in a sentence",
      "[inline](http://evil.example.test/inline)",
      "[protocol relative](//evil.example.test/rel)",
      "<https://evil.example.test/angle>",
      "[mail](mailto:someone@evil.example.test)",
      "[reference][r]\n\n[r]: https://evil.example.test/ref",
    ];
    for (const source of forms) {
      const { container, unmount } = render(<Markdown source={source} />);
      expect(container.querySelector("a"), source).toBeNull();
      expect(container.querySelector("[href], [target]"), source).toBeNull();
      expect(container.textContent, source).toContain("evil.example.test");
      unmount();
    }
    // The address is shown once when it is its own text, and beside the text otherwise.
    const { container } = render(<Markdown source={"See https://evil.example.test/a and [the note](http://evil.example.test/n)."} />);
    expect(container.textContent).toBe("See https://evil.example.test/a and the note (http://evil.example.test/n).");
  });

  it("keeps links that stay on this site, and a footnote moves on the page without a new tab", () => {
    const { container } = render(<Markdown source={"Go to [the strategy](/strategies/call_follower?tab=spec). A claim.[^1]\n\n[^1]: The source."} />);
    const local = screen.getByRole("link", { name: "the strategy" });
    expect(local.getAttribute("href")).toBe("/strategies/call_follower?tab=spec");
    expect(local.hasAttribute("target")).toBe(false);
    const hashes = [...container.querySelectorAll<HTMLAnchorElement>('a[href^="#"]')];
    expect(hashes.length).toBeGreaterThan(0);
    for (const anchor of hashes) {
      expect(anchor.hasAttribute("target")).toBe(false);
      // The place it points at exists on the page, under one of the two id forms.
      const id = anchor.getAttribute("href")!.slice(1);
      expect(document.getElementById(id) ?? document.getElementById(`user-content-${id}`) ?? document.getElementById(id.replace(/^user-content-/, ""))).not.toBeNull();
    }
  });

  it("puts a table in a scroll box that print can undo", () => {
    render(<Markdown source={SOURCE} />);
    expect(screen.getByRole("table").parentElement!.className).toBe("sv-table overflow-x-auto");
  });

  it("never renders an image: inline and reference-style images become their alt text", () => {
    const source = "Chart: ![equity curve](https://cdn.example.test/curve.png)\n\nLogo: ![the fund logo][logo]\n\n[logo]: https://cdn.example.test/logo.svg \"Logo\"\n";
    const { container } = render(<Markdown source={source} />);
    expect(container.querySelector("img")).toBeNull();
    expect(container.innerHTML).not.toContain("cdn.example.test");
    expect(container.textContent).toContain("Chart: equity curve");
    expect(container.textContent).toContain("Logo: the fund logo");
  });
});
