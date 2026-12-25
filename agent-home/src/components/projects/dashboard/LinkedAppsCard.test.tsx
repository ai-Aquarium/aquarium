// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ refresh: vi.fn() }),
}));

import { I18nProvider } from "@/i18n/client";
import enTools from "@/i18n/messages/en/tools.json";
import type { ProjectDetail } from "@/types";

import { LinkedAppsCard } from "./LinkedAppsCard";

function wrap(ui: React.ReactNode) {
  return (
    <I18nProvider locale="en" messages={{ tools: enTools }}>
      {ui}
    </I18nProvider>
  );
}

const BASE_PROJECT = {
  id: "p_1",
  slug: "hairkiss",
  name: "HairKiss",
  goal: "Maintain HairKiss",
  status: "active",
  archived: false,
  can_write: true,
  linked_apps: [
    {
      name: "project-dashboard",
      display_name: "Project Dashboard",
      hosting: "local",
      app_kind: "internal",
      link_kind: "tool_item",
      item_id: "cedd",
      item_name: "CEDD",
      preview_path: "/apps-dev/project-dashboard/",
      live_path: null,
      state: "preview",
      can_promote: true,
    },
    {
      name: "HairKiss — iOS App Store",
      display_name: "HairKiss — iOS App Store",
      hosting: "external",
      app_kind: "external",
      link_kind: "external_app",
      url: "https://apps.apple.com/hk/app/hairkiss",
      preview_path: null,
      live_path: "https://apps.apple.com/hk/app/hairkiss",
      state: "live",
      can_promote: false,
    },
  ],
} as unknown as ProjectDetail;

afterEach(() => {
  cleanup();
});

describe("LinkedAppsCard", () => {
  it("renders item-level internal links and external apps with icons, badges, and text pills", () => {
    render(wrap(<LinkedAppsCard project={BASE_PROJECT} />));
    expect(screen.getByText("Project Dashboard · CEDD")).toBeTruthy();
    expect(screen.getByText("HairKiss — iOS App Store")).toBeTruthy();
    expect(screen.getByLabelText("Internal app")).toBeTruthy();
    expect(screen.getByLabelText("External app")).toBeTruthy();
    expect(screen.getAllByText("Internal app").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("External app").length).toBeGreaterThanOrEqual(1);
  });

  it("unlinks an item-level link and adds a new external app", async () => {
    const calls: Array<{ url: string; method: string }> = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: String(input), method: init?.method ?? "GET" });
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    }) as unknown as typeof fetch;

    render(wrap(<LinkedAppsCard project={BASE_PROJECT} fetchImpl={fetchMock} />));

    const unlinkButtons = screen.getAllByRole("button", { name: "Unlink" });
    fireEvent.click(unlinkButtons[0]!);
    await waitFor(() => {
      expect(calls.some((c) => c.url === "/api/projects/app-link" && c.method === "DELETE")).toBe(true);
    });

    fireEvent.click(screen.getByRole("button", { name: /\+ Link external app/ }));
    fireEvent.change(screen.getByLabelText("App name"), { target: { value: "GitHub Repo" } });
    fireEvent.change(screen.getByLabelText("HTTPS URL"), {
      target: { value: "https://github.com/org/hairkiss" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Link app" }));

    await waitFor(() => {
      expect(screen.getByText("GitHub Repo")).toBeTruthy();
    });
  });

  it("shows link controls to ordinary project members even when can_write is false, but hides them from viewers", () => {
    const memberProject = {
      ...BASE_PROJECT,
      can_write: false,
      members: [
        { user_id: "u_member", role: "member" },
        { user_id: "u_viewer", role: "viewer" },
      ],
    } as unknown as ProjectDetail;

    render(wrap(<LinkedAppsCard project={memberProject} callerUserId="u_member" />));
    expect(screen.getByRole("button", { name: /\+ Link external app/ })).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "Unlink" })).toHaveLength(2);
    cleanup();

    render(wrap(<LinkedAppsCard project={memberProject} callerUserId="u_viewer" />));
    expect(screen.queryByRole("button", { name: /\+ Link external app/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Unlink" })).toBeNull();
  });
});
