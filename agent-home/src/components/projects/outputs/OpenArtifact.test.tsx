/** Open + Download for a produced file. */
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { InputRow } from "@/components/projects/inputs/InputRow";
import {
  downloadHref,
  inlineHref,
  OpenArtifact,
  opensInBrowser,
} from "@/components/projects/outputs/OpenArtifact";
import type { ProjectLink } from "@/types";

vi.mock("next/navigation", () => ({
  usePathname: () => "/projects",
  useRouter: () => ({ refresh: () => {}, push: () => {} }),
}));

const FILE = {
  title: "sheet.xlsx",
  link_kind: "workspace",
  link_ref: "/ws/t_1/out/sheet.xlsx",
};

describe("OpenArtifact", () => {
  it("a previewable file served by the app gets View beside Download", () => {
    const href = "/api/projects/p/artifacts/f%3At_1%3Aab/content";
    const pdfHtml = renderToStaticMarkup(
      <OpenArtifact file={{ ...FILE, title: "report.pdf", href }} />,
    );
    expect(pdfHtml).toContain('data-action="view-file"');
    expect(pdfHtml).toContain('aria-label="View report.pdf"');
    expect(pdfHtml).toContain(`href="${href}?download=1"`);
    expect(pdfHtml).toContain('aria-label="Download report.pdf"');

    const mdHtml = renderToStaticMarkup(
      <OpenArtifact
        file={{ ...FILE, title: "due-invoices-scan-2026-12-16.md", href }}
      />,
    );
    expect(mdHtml).toContain('aria-label="View due-invoices-scan-2026-12-16.md"');
    expect(mdHtml).toContain('aria-label="Download due-invoices-scan-2026-12-16.md"');
  });

  it("a served file a tab cannot show (a workbook) has Download only", () => {
    const href = "/api/projects/p/artifacts/f%3At_1%3Aab/content";
    const html = renderToStaticMarkup(
      <OpenArtifact file={{ ...FILE, href }} />,
    );
    expect(html).not.toContain('aria-label="Open sheet.xlsx"');
    expect(html).toContain('aria-label="Download sheet.xlsx"');
  });

  it("opensInBrowser goes by the recorded type, then the file name", () => {
    const href = "/api/x/content";
    expect(opensInBrowser({ title: "a", href, link_ref: null, mime: "image/png" })).toBe(true);
    expect(opensInBrowser({ title: "a.pdf", href, link_ref: null, mime: "text/html" })).toBe(false);
    expect(
      opensInBrowser({ title: "Chart", href, link_ref: "/ws/c.png", mime: "application/octet-stream" }),
    ).toBe(true);
    expect(opensInBrowser({ title: "notes.md", href, link_ref: null })).toBe(false);
    expect(opensInBrowser({ title: "sheet.xlsx", href: "https://docs.google.com/x", link_ref: null })).toBe(true);
  });

  it("an external link (a Google Doc) has Open only", () => {
    const html = renderToStaticMarkup(
      <OpenArtifact
        file={{ ...FILE, link_kind: "url", href: "https://docs.google.com/x" }}
      />,
    );
    expect(html).toContain('aria-label="Open sheet.xlsx"');
    expect(html).not.toContain("Download");
  });

  it("a storage file ref downloads through the opener", () => {
    const html = renderToStaticMarkup(
      <OpenArtifact
        file={{
          title: "a.pdf",
          href: null,
          link_kind: "file",
          link_ref: "u/p/a.pdf",
        }}
        onOpenFile={async () => {}}
        onDownloadFile={async () => {}}
      />,
    );
    expect(html).toMatch(/<button[^>]*aria-label="Download a.pdf"/);
  });

  it("a deleted file offers neither", () => {
    const html = renderToStaticMarkup(
      <OpenArtifact
        file={{
          ...FILE,
          href: null,
          missing: true,
          location: "card workspace / out",
        }}
      />,
    );
    expect(html).not.toContain("Download");
  });

  it("downloadHref keeps an existing query and avoids duplicating download=1", () => {
    expect(downloadHref("/api/x?y=1")).toBe("/api/x?y=1&download=1");
    expect(downloadHref("/api/files/abc/content?download=1")).toBe(
      "/api/files/abc/content?download=1",
    );
    expect(downloadHref("https://example.com/a.pdf")).toBeNull();
    expect(downloadHref(null)).toBeNull();
  });

  it("inlineHref strips download=1 from /api/ routes for inline preview", () => {
    expect(inlineHref("/api/files/abc/content?download=1")).toBe(
      "/api/files/abc/content",
    );
    expect(inlineHref("/api/files/abc/content?foo=1&download=1")).toBe(
      "/api/files/abc/content?foo=1",
    );
    expect(inlineHref("https://example.com/a.pdf?download=1")).toBe(
      "https://example.com/a.pdf?download=1",
    );
  });
});

describe("InputRow", () => {
  it("an input file has a Download control", () => {
    const link = {
      kind: "sample",
      ref: "leo/p/123e4567-e89b-12d3-a456-426614174000-Bid_sheet.xlsx",
      profile: "default",
      label: null,
      added_at: 0,
    } as unknown as ProjectLink;
    const html = renderToStaticMarkup(
      <InputRow slug="p" link={link} onOpen={() => {}} onDownload={() => {}} />,
    );
    expect(html).toContain('aria-label="Download Bid sheet.xlsx"');
  });
});
