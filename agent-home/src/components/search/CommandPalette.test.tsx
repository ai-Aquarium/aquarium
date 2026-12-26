// @vitest-environment jsdom
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const pushMock = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock }),
}));

import { CommandPalette } from "./CommandPalette";

describe("CommandPalette", () => {
  beforeEach(() => {
    pushMock.mockReset();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: RequestInfo | URL) => {
        const s = String(url);
        if (s.startsWith("/api/projects")) {
          return new Response(
            JSON.stringify({
              projects: [{ slug: "alpha", name: "Alpha Launch", goal: "Ship Q4" }],
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        if (s.startsWith("/api/chat/sessions")) {
          return new Response(
            JSON.stringify({
              sessions: [{ id: "sess-1", title: "Pricing review", preview: "Q4 tiers" }],
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        if (s.startsWith("/api/files")) {
          return new Response(
            JSON.stringify({ files: [{ id: "f-1", filename: "brief.md", surface: "agent_home" }] }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        if (s.startsWith("/api/tools/apps")) {
          return new Response(
            JSON.stringify({ apps: [{ name: "proxyadvisor", title: "ProxyAdvisor" }] }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        if (s.startsWith("/api/memory/rows")) {
          return new Response(
            JSON.stringify({
              rows: [{ id: "m-1", content: "Launch target is Q4.", topic: "planning", kind: "fact" }],
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        return new Response("{}", { status: 200 });
      }),
    );
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("opens on Cmd+K, searches across workspace items, supports grounded Memory lookup, and navigates", async () => {
    const { findByText, findByLabelText, findByRole, findByTestId } = render(<CommandPalette />);

    fireEvent.keyDown(window, { key: "k", metaKey: true });
    expect(await findByText("Alpha Launch")).toBeTruthy();
    expect(await findByText("Pricing review")).toBeTruthy();
    expect(await findByText("brief.md")).toBeTruthy();
    expect(await findByText("ProxyAdvisor")).toBeTruthy();

    const input = await findByLabelText("Search workspace");
    fireEvent.change(input, { target: { value: "launch" } });
    fireEvent.click(await findByRole("button", { name: "Ask Memory" }));

    const memBox = await findByTestId("palette-memory-results");
    expect(memBox.textContent).toContain("Launch target is Q4.");

    fireEvent.click(await findByText("Alpha Launch"));
    await waitFor(() => expect(pushMock).toHaveBeenCalledWith("/projects/alpha"));
  });
});
