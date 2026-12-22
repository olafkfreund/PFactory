import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { MarkdownBody } from "./MarkdownBody";

describe("MarkdownBody raw HTML", () => {
  it("keeps supported embedded HTML", () => {
    const { container } = render(
      <MarkdownBody source={"<details><summary>More</summary>\n\n**bold** text\n\n</details>"} />,
    );
    expect(container.querySelector("details > summary")?.textContent).toBe("More");
    expect(container.querySelector("details strong")?.textContent).toBe("bold");
  });

  it("strips scripts, event handlers and javascript: links", () => {
    const { container } = render(
      <MarkdownBody
        source={
          '<script>window.pwned = 1</script>\n\n<img src="https://example.com/a.png" onerror="alert(1)" alt="pic">\n\n<a href="javascript:alert(1)">link</a>'
        }
      />,
    );
    expect(container.querySelector("script")).toBeNull();
    expect(screen.getByAltText("pic").hasAttribute("onerror")).toBe(false);
    expect(screen.getByText("link").getAttribute("href") ?? "").not.toContain("javascript:");
  });
});
