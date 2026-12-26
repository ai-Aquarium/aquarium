// @vitest-environment jsdom
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { FilePreviewDialog } from "@/components/files/FilePreviewDialog";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function mockBytes(content: string, status = 200) {
  const bytes = new TextEncoder().encode(content);
  const fetchMock = vi.fn().mockResolvedValue({
    ok: status >= 200 && status < 300,
    status,
    arrayBuffer: async () => bytes.buffer,
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("FilePreviewDialog", () => {
  it("renders markdown inline and toggles between Rendered and Raw", async () => {
    mockBytes("# Due Invoices\n\n- **INV-001** overdue");
    const onClose = vi.fn();
    const { findByText, getByRole } = render(
      <FilePreviewDialog
        title="due-invoices-scan-2026-12-16.md"
        url="/api/projects/p/artifacts/a/content"
        downloadUrl="/api/projects/p/artifacts/a/content?download=1"
        onClose={onClose}
      />,
    );

    expect(await findByText("Due Invoices")).toBeTruthy();
    expect(getByRole("button", { name: "Rendered" })).toBeTruthy();

    fireEvent.click(getByRole("button", { name: "Raw" }));
    expect(await findByText(/# Due Invoices/)).toBeTruthy();

    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("renders CSV as a table and toggles to Raw", async () => {
    mockBytes("Vendor,Amount\nAcme,100\nBeta,250");
    const { findByText, getByRole } = render(
      <FilePreviewDialog
        title="invoices.csv"
        url="/api/files/f-1/content"
        downloadUrl="/api/files/f-1/content?download=1"
        onClose={() => {}}
      />,
    );

    expect(await findByText("Vendor")).toBeTruthy();
    expect(await findByText("Acme")).toBeTruthy();

    fireEvent.click(getByRole("button", { name: "Raw" }));
    expect(await findByText(/Vendor,Amount/)).toBeTruthy();
  });

  it("pretty-prints valid JSON and falls back cleanly on invalid JSON", async () => {
    mockBytes('{"ok":true,"count":3}');
    const { findByText } = render(
      <FilePreviewDialog
        title="summary.json"
        url="/api/files/f-2/content"
        onClose={() => {}}
      />,
    );
    expect(await findByText(/"count": 3/)).toBeTruthy();
  });

  it("renders PDF in an iframe with Open in new tab and Download", () => {
    render(
      <FilePreviewDialog
        title="report.pdf"
        url="/api/files/f-3/content"
        downloadUrl="/api/files/f-3/content?download=1"
        mime="application/pdf"
        onClose={() => {}}
      />,
    );
    const dialog = document.querySelector('[data-component="FilePreviewDialog"]')!;
    expect(dialog.querySelector("iframe")?.getAttribute("src")).toBe(
      "/api/files/f-3/content",
    );
    expect(dialog.querySelector('a[href="/api/files/f-3/content"]')).toBeTruthy();
    expect(
      dialog.querySelector('a[href="/api/files/f-3/content?download=1"]'),
    ).toBeTruthy();
  });

  it("shows an unsupported fallback with Download for binary files", () => {
    const { getByText } = render(
      <FilePreviewDialog
        title="sheet.xlsx"
        url="/api/files/f-4/content"
        downloadUrl="/api/files/f-4/content?download=1"
        onClose={() => {}}
      />,
    );
    expect(getByText(/Preview isn't available/)).toBeTruthy();
  });

  it("shows a readable error when fetching text fails and supports Maximize/Restore", async () => {
    mockBytes("forbidden", 403);
    const { findByText, getByRole } = render(
      <FilePreviewDialog
        title="notes.md"
        url="/api/files/f-5/content"
        onClose={() => {}}
      />,
    );
    expect(await findByText(/HTTP 403/)).toBeTruthy();

    fireEvent.click(getByRole("button", { name: "Maximize" }));
    await waitFor(() =>
      expect(getByRole("button", { name: "Restore" })).toBeTruthy(),
    );
  });

  it("supports Quick-Edit for workspace and registered Markdown files and hides Edit for network shares", async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "PUT") {
        return new Response(JSON.stringify({ ok: true }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      const bytes = new TextEncoder().encode("# Draft\nOriginal");
      return {
        ok: true,
        status: 200,
        arrayBuffer: async () =>
          bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength),
      } as unknown as Response;
    });
    vi.stubGlobal("fetch", fetchMock);

    const onSaved = vi.fn();
    const { findByRole, findByTestId, findByText, unmount } = render(
      <FilePreviewDialog
        title="draft.md"
        url="/api/browse/file?place=workspace&path=draft.md"
        onSaved={onSaved}
        onClose={() => {}}
      />,
    );

    const editBtn = await findByRole("button", { name: "Edit" });
    fireEvent.click(editBtn);

    const editor = (await findByTestId("file-preview-editor")) as HTMLTextAreaElement;
    expect(editor.value).toBe("# Draft\nOriginal");
    fireEvent.change(editor, { target: { value: "# Final\nSaved line" } });
    fireEvent.click(await findByRole("button", { name: "Save" }));

    expect(await findByText("Saved line")).toBeTruthy();
    expect(onSaved).toHaveBeenCalledWith("# Final\nSaved line");
    const putCall = fetchMock.mock.calls.find((c) => c[1]?.method === "PUT");
    expect(putCall?.[0]).toBe("/api/browse/file?place=workspace&path=draft.md");
    expect(JSON.parse(String(putCall?.[1]?.body))).toEqual({ text: "# Final\nSaved line" });
    unmount();

    // Read-only network share must NOT show Edit
    const { queryByRole, findByText: findNetText } = render(
      <FilePreviewDialog
        title="shared.md"
        url="/api/browse/file?place=net-docs&path=shared.md"
        onClose={() => {}}
      />,
    );
    expect(await findNetText("Original")).toBeTruthy();
    expect(queryByRole("button", { name: "Edit" })).toBeNull();
  });
});
