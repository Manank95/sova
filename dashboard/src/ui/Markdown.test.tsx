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

    const link = screen.getByRole("link", { name: "the plan" });
    expect(link.getAttribute("href")).toBe("https://example.test/plan");
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
    expect(screen.getByText("a trap").getAttribute("href")).toBeNull();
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
