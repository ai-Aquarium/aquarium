import { describe, expect, it } from "vitest";

import {
  filePreviewKind,
  isPreviewableFile,
  isTsvFile,
  parseCsvRows,
} from "@/lib/http/file-preview";

describe("filePreviewKind", () => {
  it("classifies markdown, csv/tsv, json, and text/code files", () => {
    expect(filePreviewKind("due-invoices-scan-2026-12-16.md")).toBe("markdown");
    expect(filePreviewKind("report", "text/markdown")).toBe("markdown");
    expect(filePreviewKind("data.csv")).toBe("csv");
    expect(filePreviewKind("data.tsv")).toBe("csv");
    expect(isTsvFile("data.tsv")).toBe(true);
    expect(isTsvFile("data.csv")).toBe(false);
    expect(filePreviewKind("payload.json")).toBe("json");
    expect(filePreviewKind("script.py")).toBe("text");
    expect(filePreviewKind("notes.txt")).toBe("text");
    expect(filePreviewKind("config.yaml")).toBe("text");
  });

  it("classifies media, pdf, html, and unsupported binary files", () => {
    expect(filePreviewKind("brief.pdf")).toBe("pdf");
    expect(filePreviewKind("photo.png")).toBe("image");
    expect(filePreviewKind("voice.mp3")).toBe("audio");
    expect(filePreviewKind("clip.mp4")).toBe("video");
    expect(filePreviewKind("deck.html")).toBe("html");
    expect(filePreviewKind("sheet.xlsx")).toBe("unsupported");
    expect(filePreviewKind("contract.docx")).toBe("unsupported");
    expect(filePreviewKind("archive.zip")).toBe("unsupported");
  });

  it("prefers filename extension when mime is generic octet-stream", () => {
    expect(filePreviewKind("due-invoices.md", "application/octet-stream")).toBe(
      "markdown",
    );
    expect(isPreviewableFile("due-invoices.md", "application/octet-stream")).toBe(
      true,
    );
    expect(isPreviewableFile("sheet.xlsx", "application/octet-stream")).toBe(
      false,
    );
  });
});

describe("parseCsvRows", () => {
  it("parses quoted commas, escaped quotes, and CRLF", () => {
    const { rows, truncated } = parseCsvRows(
      'Name,Notes,Amount\r\n"Acme, Inc.","Said ""hello""",1200\r\nBeta,Plain,450\r\n',
    );
    expect(truncated).toBe(false);
    expect(rows).toEqual([
      ["Name", "Notes", "Amount"],
      ["Acme, Inc.", 'Said "hello"', "1200"],
      ["Beta", "Plain", "450"],
    ]);
  });

  it("supports tab-delimited TSV and caps rows with truncated flag", () => {
    const lines = Array.from({ length: 12 }, (_, i) => `k${i}\tv${i}`).join("\n");
    const { rows, truncated } = parseCsvRows(lines, "\t", 5);
    expect(truncated).toBe(true);
    expect(rows).toHaveLength(5);
    expect(rows[0]).toEqual(["k0", "v0"]);
  });
});
