// @vitest-environment jsdom
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { SaveReplyDialog } from "./SaveReplyDialog";

describe("SaveReplyDialog", () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    fetchMock.mockReset();
    fetchMock.mockImplementation(async (url: RequestInfo | URL, init?: RequestInit) => {
      const s = String(url);
      if (s.startsWith("/api/projects?limit=50")) {
        return new Response(
          JSON.stringify({ projects: [{ slug: "alpha", name: "Alpha Launch" }] }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (s === "/api/projects/alpha/files/upload" && init?.method === "POST") {
        return new Response(JSON.stringify({ ok: true }), { status: 200 });
      }
      if (s === "/api/projects/alpha/cards" && init?.method === "POST") {
        return new Response(JSON.stringify({ id: "card-1" }), { status: 200 });
      }
      return new Response("{}", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("uploads an assistant reply as a Markdown project file", async () => {
    const { findByRole, findByTestId } = render(
      <SaveReplyDialog text={"# Weekly Summary\n- Item 1"} onClose={() => {}} />,
    );

    const saveBtn = await findByRole("button", { name: "Save file" });
    await waitFor(() => expect((saveBtn as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(saveBtn);

    const ok = await findByTestId("save-reply-success");
    expect(ok.textContent).toContain("weekly-summary.md");
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/projects/alpha/files/upload",
      expect.objectContaining({ method: "POST" }),
    );
  });

  it("creates a Kanban Plan Card from an assistant reply", async () => {
    const { findByRole, findByTestId } = render(
      <SaveReplyDialog text={"# Follow up with vendor\nConfirm pricing"} onClose={() => {}} />,
    );

    fireEvent.click(await findByRole("tab", { name: "Plan Card" }));
    const createBtn = await findByRole("button", { name: "Create card" });
    await waitFor(() => expect((createBtn as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(createBtn);

    const ok = await findByTestId("save-reply-success");
    expect(ok.textContent).toContain("Follow up with vendor");
    const call = fetchMock.mock.calls.find((c) => c[0] === "/api/projects/alpha/cards");
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({
      title: "Follow up with vendor",
      body: "# Follow up with vendor\nConfirm pricing",
    });
  });
});
