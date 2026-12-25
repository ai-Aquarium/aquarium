// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { I18nProvider } from "@/i18n/client";
import enTools from "@/i18n/messages/en/tools.json";
import type { PickerOptionsResponse } from "@/types";

import { isSafeAppReturnUrl, ProjectLinkPicker } from "./ProjectLinkPicker";

function wrap(ui: React.ReactNode) {
  return (
    <I18nProvider locale="en" messages={{ tools: enTools }}>
      {ui}
    </I18nProvider>
  );
}

const SAMPLE_OPTIONS: PickerOptionsResponse = {
  app: {
    name: "project-dashboard",
    display_name: "Project Dashboard",
    app_kind: "internal",
    hosting: "local",
    mode: "dev",
  },
  item_id: "cedd",
  item_name: "CEDD",
  return_url: "/apps-dev/project-dashboard/",
  projects: [
    {
      id: "p_1",
      slug: "manage-all-projects",
      short_ref: "P60",
      name: "Manage all of my projects",
      goal: "Build project dashboard",
      status: "active",
      run_count: 1,
      created_at: 1700000000,
      already_linked: false,
      url: "/projects/manage-all-projects",
    },
    {
      id: "p_2",
      slug: "hair-kiss",
      short_ref: "P64",
      name: "Hair Kiss",
      goal: "Maintain and support Hair Kiss",
      status: "active",
      run_count: 0,
      created_at: 1700000001,
      already_linked: false,
      url: "/projects/hair-kiss",
    },
  ],
};

afterEach(() => {
  cleanup();
});

describe("isSafeAppReturnUrl", () => {
  it("accepts same-origin app paths and rejects open redirects", () => {
    expect(isSafeAppReturnUrl("/apps-dev/project-dashboard/", "project-dashboard")).toBe(true);
    expect(isSafeAppReturnUrl("/apps/project-dashboard/items?tab=1", "project-dashboard")).toBe(true);
    expect(isSafeAppReturnUrl("https://evil.example/apps-dev/project-dashboard/", "project-dashboard")).toBe(false);
    expect(isSafeAppReturnUrl("//evil.example/apps-dev/project-dashboard/", "project-dashboard")).toBe(false);
    expect(isSafeAppReturnUrl("/apps-dev/other-app/", "project-dashboard")).toBe(false);
    expect(isSafeAppReturnUrl("/apps-dev/project-dashboard/../../settings", "project-dashboard")).toBe(false);
  });
});

describe("ProjectLinkPicker", () => {
  it("renders header, badge, search, existing projects, Create & link, and Cancel & return", async () => {
    const onNavigate = vi.fn();
    const fetchMock = vi.fn(async () =>
      new Response(
        JSON.stringify({
          ok: true,
          created: true,
          project: { id: "p_new", slug: "cedd", name: "CEDD", url: "/projects/cedd" },
          link: {},
          return_url: "/apps-dev/project-dashboard/?linked=1&linked_project_slug=cedd",
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    ) as unknown as typeof fetch;

    render(
      wrap(
        <ProjectLinkPicker
          app="project-dashboard"
          item="cedd"
          name="CEDD"
          returnUrl="/apps-dev/project-dashboard/"
          initialData={SAMPLE_OPTIONS}
          fetchImpl={fetchMock}
          onNavigate={onNavigate}
        />,
      ),
    );

    expect(screen.getByText(/Linking "CEDD" from Project Dashboard/)).toBeTruthy();
    expect(screen.getByLabelText("Internal app")).toBeTruthy();
    expect(screen.getAllByTestId("picker-project-row")).toHaveLength(2);

    // Search filters list and shows no-results state when unmatched
    const search = screen.getByPlaceholderText(/Search your Aquarium Projects/);
    fireEvent.change(search, { target: { value: "Hair" } });
    expect(screen.getAllByTestId("picker-project-row")).toHaveLength(1);

    fireEvent.change(search, { target: { value: "Nonexistent" } });
    expect(screen.getByTestId("picker-no-results-state")).toBeTruthy();

    // Create & link posts and navigates to returned URL
    fireEvent.click(screen.getByRole("button", { name: /\+ Create & link "CEDD"/ }));
    await waitFor(() => {
      expect(onNavigate).toHaveBeenCalledWith(
        "/apps-dev/project-dashboard/?linked=1&linked_project_slug=cedd",
      );
    });
  });

  it("renders empty state when user has no linkable projects", () => {
    const onNavigate = vi.fn();
    render(
      wrap(
        <ProjectLinkPicker
          app="project-dashboard"
          item="cedd"
          name="CEDD"
          returnUrl="/apps-dev/project-dashboard/"
          initialData={{ ...SAMPLE_OPTIONS, projects: [] }}
          onNavigate={onNavigate}
        />,
      ),
    );
    expect(screen.getByTestId("picker-empty-state")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Cancel & return to Project Dashboard/ }));
    expect(onNavigate).toHaveBeenCalledWith("/apps-dev/project-dashboard/");
  });

  it("renders not-allowed state on 403 and error state on 500", async () => {
    const fetch403 = vi.fn(async () =>
      new Response(JSON.stringify({ detail: "No access" }), { status: 403 }),
    ) as unknown as typeof fetch;

    render(
      wrap(
        <ProjectLinkPicker
          app="private-app"
          item="cedd"
          name="CEDD"
          returnUrl="/apps-dev/private-app/"
          fetchImpl={fetch403}
          onNavigate={vi.fn()}
        />,
      ),
    );
    await waitFor(() => {
      expect(screen.getByTestId("picker-not-allowed-state")).toBeTruthy();
    });
    cleanup();

    const fetch500 = vi.fn(async () =>
      new Response(JSON.stringify({ detail: "Box unreachable" }), { status: 500 }),
    ) as unknown as typeof fetch;
    render(
      wrap(
        <ProjectLinkPicker
          app="project-dashboard"
          item="cedd"
          name="CEDD"
          returnUrl="/apps-dev/project-dashboard/"
          fetchImpl={fetch500}
          onNavigate={vi.fn()}
        />,
      ),
    );
    await waitFor(() => {
      expect(screen.getByTestId("picker-error-state")).toBeTruthy();
    });
  });

  it("rejects unsafe return URL immediately with invalid state", () => {
    render(
      wrap(
        <ProjectLinkPicker
          app="project-dashboard"
          item="cedd"
          name="CEDD"
          returnUrl="https://evil.example/apps-dev/project-dashboard/"
          onNavigate={vi.fn()}
        />,
      ),
    );
    expect(screen.getByTestId("picker-invalid-state")).toBeTruthy();
  });

  it("hides Create & link actions when API reports can_create: false (viewer)", () => {
    render(
      wrap(
        <ProjectLinkPicker
          app="project-dashboard"
          item="cedd"
          name="CEDD"
          returnUrl="/apps-dev/project-dashboard/"
          initialData={{ ...SAMPLE_OPTIONS, can_create: false }}
          onNavigate={vi.fn()}
        />,
      ),
    );
    expect(screen.queryByRole("button", { name: /Create & link/i })).toBeNull();
    expect(screen.getAllByTestId("picker-project-row")).toHaveLength(2);
  });

  it("reuses the same Idempotency-Key when retrying Create & link after a failed attempt", async () => {
    const keys: string[] = [];
    let attempt = 0;
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      attempt += 1;
      const headers = (init?.headers ?? {}) as Record<string, string>;
      keys.push(headers["Idempotency-Key"] ?? "");
      if (attempt === 1) {
        throw new Error("network lost");
      }
      return new Response(
        JSON.stringify({
          ok: true,
          created: true,
          project: { id: "p_new", slug: "cedd", name: "CEDD", url: "/projects/cedd" },
          link: {},
          return_url: "/apps-dev/project-dashboard/?linked=1&linked_project_slug=cedd",
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      );
    }) as unknown as typeof fetch;

    const onNavigate = vi.fn();
    render(
      wrap(
        <ProjectLinkPicker
          app="project-dashboard"
          item="cedd"
          name="CEDD"
          returnUrl="/apps-dev/project-dashboard/"
          initialData={SAMPLE_OPTIONS}
          fetchImpl={fetchMock}
          onNavigate={onNavigate}
        />,
      ),
    );

    const createBtn = screen.getByRole("button", { name: /\+ Create & link/ });
    fireEvent.click(createBtn);
    await waitFor(() => {
      expect(screen.getByTestId("picker-commit-error")).toBeTruthy();
    });

    fireEvent.click(createBtn);
    await waitFor(() => {
      expect(onNavigate).toHaveBeenCalledWith(
        "/apps-dev/project-dashboard/?linked=1&linked_project_slug=cedd",
      );
    });
    expect(keys).toHaveLength(2);
    expect(keys[0]).toBeTruthy();
    expect(keys[0]).toBe(keys[1]);
  });
});
