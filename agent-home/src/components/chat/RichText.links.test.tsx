// @vitest-environment jsdom
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { RichText } from "@/components/chat/RichText";

function relOf(html: string, href: string): string | null {
  const doc = new DOMParser().parseFromString(html, "text/html");
  return doc.querySelector(`a[href="${href}"]`)?.getAttribute("rel") ?? null;
}

describe("RichText links", () => {
  it("keeps the Referer on same-origin file links so the /api guard admits them", () => {
    const abs = `${window.location.origin}/api/files/abc/content`;
    const html = renderToStaticMarkup(
      <RichText content={`[chart](/api/files/abc/content) and [abs](${abs})`} />,
    );
    expect(relOf(html, "/api/files/abc/content")).toBe("noopener");
    expect(relOf(html, abs)).toBe("noopener");
  });

  it("still strips the Referer on links to other sites", () => {
    const html = renderToStaticMarkup(
      <RichText content="[docs](https://example.com/x) [proto](//evil.example/x)" />,
    );
    expect(relOf(html, "https://example.com/x")).toBe("noopener noreferrer");
    expect(relOf(html, "//evil.example/x")).toBe("noopener noreferrer");
  });

  it("normalizes mistyped-host UUID /api/files/... links to same-origin paths", () => {
    const uid = "966ba56f-3e13-4fa2-9a79-837114a41f8f";
    const typo = `https://home.leolai.ai-and-i.io/api/files/${uid}/content?download=1`;
    const html = renderToStaticMarkup(<RichText content={`[v0.16](${typo})`} />);
    const expected = `/api/files/${uid}/content?download=1`;
    expect(relOf(html, expected)).toBe("noopener");
    expect(html).not.toContain("home.leolai.ai-and-i.io");
  });
});

describe("RichText viewer links", () => {
  it("draws /view/<id> as an Open page chip that stays in this tab, with Download", () => {
    const html = renderToStaticMarkup(<RichText content="[Oct vs Nov chart](/view/abc)" />);
    const doc = new DOMParser().parseFromString(html, "text/html");
    const open = doc.querySelector('[data-component="ViewerLink"] a[data-action="open-page"]')!;
    expect(open.getAttribute("href")).toBe("/view/abc");
    expect(open.getAttribute("target")).toBeNull();
    expect(open.textContent).toContain("Oct vs Nov chart");
    expect(
      doc.querySelector('[data-component="ViewerLink"] a[data-action="download"]')?.getAttribute("href"),
    ).toBe("/api/files/abc/content?download=1");
  });
});
