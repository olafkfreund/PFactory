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

describe("MarkdownBody raw HTML across blank lines", () => {
  // parse5 8 under hast-util-raw 9.1.0 threw "reading 'chars'" on some of these.
  it.each([
    ["div", "<div>Hello world\n\nMore text.\n\n</div>", "More text."],
    ["nested div", "<div>\n<div>inner\n\ndeep text\n\n</div>\n\n</div>", "deep text"],
    ["table", "<table>\n<tr><td>\n\ncell text\n\n</td></tr>\n</table>", "cell text"],
    ["details", "<details>\n<summary>Sum</summary>\n\nhidden text\n\n</details>", "hidden text"],
    ["comment", "<!-- note\n\nstill note -->\n\nshown text", "shown text"],
    ["unclosed tag", "<div>Open text\n\nlater text", "later text"],
    ["text after a block", "<div>block</div>\n\ntrailing text", "trailing text"],
  ])("renders %s", (_name, source, expected) => {
    const { container } = render(<MarkdownBody source={source} />);
    expect(container.textContent).toContain(expected);
  });
});
