// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Tool } from "@/types";

import { AppCard, type AppCardItem } from "./AppCard";
import { ToolsRegistry, type ToolsPageData } from "./ToolsRegistry";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ refresh: vi.fn(), push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/tools",
}));

afterEach(() => {
  cleanup();
});

function wrap(node: React.ReactNode) {
  return node;
}

const PREVIEW_ITEM: AppCardItem = {
  name: "expense-tracker",
  display_name: "Expense Tracker",
  preview_path: "/apps-dev/expense-tracker/",
  live_path: null,
  state: "preview",
  preview_only: true,
  preview_opened_at: null,
  can_promote: true,
};

describe("AppCard states & MakeItLiveDialog", () => {
  it("renders preview state with Open preview and Make it live buttons", () => {
    render(wrap(<AppCard item={PREVIEW_ITEM} />));
    expect(screen.getByText("Expense Tracker")).toBeTruthy();
    expect(screen.getByTestId("app-state-pill").textContent).toContain("Preview");
    const openLink = screen.getByRole("link", { name: /Open preview/i });
    expect(openLink.getAttribute("href")).toBe("/apps-dev/expense-tracker/");
    expect(screen.getByRole("button", { name: /Make it live/i })).toBeTruthy();
  });

  it("renders QueueChip when queuePositions are provided", () => {
    render(
      wrap(
        <AppCard
          item={PREVIEW_ITEM}
          queuePositions={[
            {
              id: "b-1",
              resource: "app-build",
              resource_label_key: "queue.resource.appBuild",
              resource_label: "App builds",
              kind: "build",
              title: "Rebuild expense-tracker",
              position: 2,
              running: 1,
              waiting: 3,
              ahead: 1,
              capacity: 1,
              waited_s: 12,
              ref: { type: "build", app_name: "expense-tracker" },
            },
          ]}
        />,
      ),
    );
    const chip = screen.getByRole("link", { name: /Waiting · #2 in App builds/i });
    expect(chip.getAttribute("href")).toBe("/queue#app-build");
  });

  it("renders asleep state with wake notice and Wake & open preview button", () => {
    render(
      wrap(
        <AppCard
          item={{ ...PREVIEW_ITEM, name: "team-polls", display_name: "Team Polls", state: "asleep" }}
        />,
      ),
    );
    expect(screen.getByTestId("app-state-pill").textContent).toContain("Asleep");
    expect(screen.getByText(/opens automatically in a few seconds/i)).toBeTruthy();
    expect(screen.getByRole("link", { name: /Wake & open preview/i })).toBeTruthy();
  });

  it("renders making_live state with disabled actions and progress message", () => {
    render(wrap(<AppCard item={PREVIEW_ITEM} stateOverride="making_live" />));
    expect(screen.getByTestId("app-state-pill").textContent).toContain("Making live");
    expect(screen.getByText(/Copying app to live address/i)).toBeTruthy();
    const buttons = screen.getAllByRole("button");
    expect(buttons.every((b) => (b as HTMLButtonElement).disabled)).toBe(true);
  });

  it("renders live state with Open live app pointing to live_path", () => {
    render(
      wrap(
        <AppCard
          item={{
            ...PREVIEW_ITEM,
            live_path: "/apps/expense-tracker/",
            state: "live",
            preview_only: false,
          }}
        />,
      ),
    );
    expect(screen.getByTestId("app-state-pill").textContent).toContain("Live");
    const liveLink = screen.getByRole("link", { name: /Open live app/i });
    expect(liveLink.getAttribute("href")).toBe("/apps/expense-tracker/");
  });

  it("opens MakeItLiveDialog, calls POST /api/tools/apps/{name}/promote with mode dev, and transitions to live", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ ok: true, tool_name: "expense-tracker" }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    const onPromoted = vi.fn();

    render(wrap(<AppCard item={PREVIEW_ITEM} fetchImpl={fetchMock} onPromoted={onPromoted} skipRefresh />));

    fireEvent.click(screen.getByRole("button", { name: /Make it live/i }));
    expect(screen.getByRole("dialog")).toBeTruthy();
    expect(screen.getByText("Make Expense Tracker live?")).toBeTruthy();
    expect(screen.getByText(/Copied to your live address/i)).toBeTruthy();
    expect(screen.getByText(/Starts its own live database/i)).toBeTruthy();
    expect(screen.getByText(/Preview stays for further changes/i)).toBeTruthy();

    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: /Make it live/i }));

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/tools/apps/expense-tracker/promote",
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({ mode: "dev" }),
        }),
      );
    });

    await waitFor(() => {
      expect(screen.getByTestId("app-state-pill").textContent).toContain("Live");
    });
    expect(onPromoted).toHaveBeenCalledTimes(1);
  });

  it("shows approval_pending state when promote returns pending approval", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          ok: false,
          pending_approval: true,
          approval_ref: "apr_123",
          detail: "Waiting for box owner approval.",
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    );

    render(wrap(<AppCard item={PREVIEW_ITEM} fetchImpl={fetchMock} skipRefresh />));

    fireEvent.click(screen.getByRole("button", { name: /Make it live/i }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: /Make it live/i }));

    await waitFor(() => {
      expect(screen.getByTestId("app-state-pill").textContent).toContain("Waiting for approval");
    });
    expect(screen.getByText("Waiting for box owner approval.")).toBeTruthy();
  });

  it("shows failed state with error and retries when Try again is clicked", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: "Not enough memory to start the live copy." }), {
          status: 500,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValue(
        new Response(JSON.stringify({ ok: true, tool_name: "expense-tracker" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );

    render(wrap(<AppCard item={PREVIEW_ITEM} fetchImpl={fetchMock} skipRefresh />));

    fireEvent.click(screen.getByRole("button", { name: /Make it live/i }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: /Make it live/i }));

    await waitFor(() => {
      expect(screen.getByTestId("app-state-pill").textContent).toContain("Couldn't make live");
    });
    expect(screen.getByRole("alert").textContent).toContain("Not enough memory");

    fireEvent.click(screen.getByRole("button", { name: /Try again/i }));

    await waitFor(() => {
      expect(screen.getByTestId("app-state-pill").textContent).toContain("Live");
    });
    expect(fetchMock).toHaveBeenCalledTimes(4);
    expect(fetchMock.mock.calls[2][0]).toBe("/api/tools/apps/expense-tracker/visibility");
    expect(JSON.parse(String(fetchMock.mock.calls[2][1]?.body))).toEqual({
      visibility: "private",
      mode: "prod",
    });
    expect(fetchMock.mock.calls[3][0]).toBe("/api/tools/apps/expense-tracker/enabled");
    expect(JSON.parse(String(fetchMock.mock.calls[3][1]?.body))).toEqual({
      enabled: true,
      mode: "prod",
    });
  });
});

describe("ToolsRegistry Previews section", () => {
  const previewTool: Tool = {
    id: "t-preview-1",
    name: "expense-tracker",
    display_name: "Expense Tracker",
    kind: "in_house",
    hosting: "local",
    visibility: "private",
    enabled: true,
    mode: "dev",
    preview_only: true,
    preview_path: "/apps-dev/expense-tracker/",
    live_path: null,
    state: "preview",
    preview_opened_at: null,
    owner_user_id: "u-1",
    stack: "nextjs",
    status: "enabled",
    mcp_endpoint_ref: null,
    web_url: null,
    config_json: {},
  };

  const liveTool: Tool = {
    id: "t-live-1",
    name: "crm-lite",
    display_name: "CRM Lite",
    kind: "in_house",
    hosting: "local",
    visibility: "shared",
    enabled: true,
    mode: "prod",
    preview_only: false,
    preview_path: "/apps-dev/crm-lite/",
    live_path: "/apps/crm-lite/",
    state: "live",
    owner_user_id: "u-1",
    stack: "nextjs",
    status: "enabled",
    mcp_endpoint_ref: null,
    web_url: null,
    config_json: {},
  };

  it("renders archived state without Open preview or Make it live actions", () => {
    render(
      wrap(
        <AppCard
          item={{
            ...PREVIEW_ITEM,
            name: "old-probe",
            display_name: "Old Probe",
            state: "archived",
            preview_only: false,
          }}
        />,
      ),
    );
    expect(screen.getByTestId("app-state-pill").textContent).toContain("Archived");
    expect(screen.queryByRole("link", { name: /Open preview/i })).toBeNull();
    expect(screen.queryByRole("link", { name: /Wake & open preview/i })).toBeNull();
    expect(screen.queryByRole("link", { name: /Open live app/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /Make it live/i })).toBeNull();
  });

  it("renders preview_only apps in the Previews sub-group while keeping live and archived apps in Internal apps", () => {
    const archivedTool: Tool = {
      ...previewTool,
      id: "t-archived-1",
      name: "archived-probe",
      display_name: "Archived Probe",
      enabled: false,
      status: "disabled",
      preview_only: false,
      state: "archived",
      lifecycle_state: "archived",
    };
    const data: ToolsPageData = {
      configured: true,
      mode: "prod",
      tools: [previewTool, liveTool, archivedTool],
      health: { "crm-lite": { health: "ok" } },
    };

    const { container } = render(
      wrap(
        <ToolsRegistry
          data={data}
          viewer={{ user_id: "u-1", role: "owner", is_owner: true }}
          initialPins={[]}
        />,
      ),
    );

    const previewsSection = container.querySelector('[data-section="previews"]');
    const localSection = container.querySelector('[data-section="local"]');
    expect(previewsSection).toBeTruthy();
    expect(localSection).toBeTruthy();
    expect(previewsSection?.textContent).toContain("Expense Tracker");
    expect(previewsSection?.textContent).toContain("1 ready to review");
    expect(previewsSection?.textContent).not.toContain("Archived Probe");
    const localGrid = localSection?.querySelector('[data-component="AppGrid"]');
    expect(localGrid?.textContent).toContain("CRM Lite");
    expect(localGrid?.textContent).toContain("Archived Probe");
    expect(localGrid?.textContent).not.toContain("Expense Tracker");

    // Clicking the archived tile opens ToolActionsSheet with Restore & Purge, not Open preview / Make it live.
    fireEvent.click(
      within(localGrid as HTMLElement).getByRole("button", {
        name: /^Archived Probe, internal app, Off$/i,
      }),
    );
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByRole("button", { name: /Restore/i })).toBeTruthy();
    expect(within(dialog).getByRole("button", { name: /Delete data for good/i })).toBeTruthy();
    expect(within(dialog).queryByRole("link", { name: /Open/i })).toBeNull();
    expect(within(dialog).queryByRole("button", { name: /Make it live/i })).toBeNull();
  });
});
