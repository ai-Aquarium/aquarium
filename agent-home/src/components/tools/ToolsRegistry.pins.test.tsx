// @vitest-environment jsdom
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const router = vi.hoisted(() => ({ push: vi.fn(), refresh: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));

import { ToolsRegistry, type ToolsPageData } from "@/components/tools/ToolsRegistry";
import { resetToolPinsCache } from "@/components/tools/useToolPins";
import type { Tool } from "@/types";

const TOOL = (over: Partial<Tool>): Tool =>
  ({
    id: over.id ?? over.name ?? "t",
    name: "habit-tracker",
    kind: "in_house",
    hosting: "local",
    owner_user_id: "leo",
    visibility: "private",
    mode: "prod",
    enabled: true,
    config_json: {},
    display_name: null,
    icon: null,
    icon_color: null,
    icon_asset_id: null,
    icon_source: "generated",
    public_url: null,
    dashboard_url: null,
    build_state: "ready",
    ...over,
  }) as Tool;

const DATA = (tools: Tool[]): ToolsPageData => ({
  configured: true,
  mode: "prod",
  tools,
  health: {},
});

const LEO = { user_id: "leo", role: "owner" as const, is_owner: true };

afterEach(() => {
  cleanup();
  resetToolPinsCache();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("ToolsRegistry pinning", () => {
  it("shows pin controls on internal apps only, never on external apps or helpers", () => {
    const { container } = render(
      <ToolsRegistry
        viewer={LEO}
        initialPins={["habit-tracker"]}
        data={DATA([
          TOOL({ id: "habit-tracker", name: "habit-tracker" }),
          TOOL({ id: "shop", name: "shop", kind: "external", hosting: "external", public_url: "https://shop.example.com" }),
          TOOL({ id: "pdf", name: "pdf-helper", kind: "remote", hosting: undefined as never }),
        ])}
      />,
    );

    const localPin = container.querySelector('[data-section="local"] [data-action="toggle-pin"]');
    const extPin = container.querySelector('[data-section="external"] [data-action="toggle-pin"]');
    const helperPin = container.querySelector('[data-section="helpers"] [data-action="toggle-pin"]');
    expect(localPin).not.toBeNull();
    expect(localPin!.getAttribute("data-pinned")).toBe("true");
    expect(extPin).toBeNull();
    expect(helperPin).toBeNull();
  });

  it("pins and unpins an internal app via PUT /api/me/tool-pins", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ pins: ["notes"] }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ pins: [] }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );
    vi.stubGlobal("fetch", fetchMock);

    const { container } = render(
      <ToolsRegistry
        viewer={LEO}
        initialPins={[]}
        data={DATA([TOOL({ id: "notes", name: "notes" })])}
      />,
    );

    const btn = container.querySelector('[data-action="toggle-pin"]')!;
    expect(btn.getAttribute("data-pinned")).toBe("false");

    fireEvent.click(btn);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    expect(fetchMock.mock.calls[0][0]).toBe("/api/me/tool-pins");
    expect((fetchMock.mock.calls[0][1] as RequestInit).method).toBe("PUT");
    expect(JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))).toEqual({ pins: ["notes"] });
    await waitFor(() => expect(btn.getAttribute("data-pinned")).toBe("true"));

    fireEvent.click(btn);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(JSON.parse(String((fetchMock.mock.calls[1][1] as RequestInit).body))).toEqual({ pins: [] });
    await waitFor(() => expect(btn.getAttribute("data-pinned")).toBe("false"));
  });

  it("hides pin controls gracefully when /api/me/tool-pins returns 404", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response("Not found", { status: 404 }));
    vi.stubGlobal("fetch", fetchMock);

    const { container } = render(
      <ToolsRegistry viewer={LEO} data={DATA([TOOL({ id: "notes", name: "notes" })])} />,
    );

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/me/tool-pins", { cache: "no-store" }));
    expect(container.querySelector('[data-action="toggle-pin"]')).toBeNull();
  });
});
