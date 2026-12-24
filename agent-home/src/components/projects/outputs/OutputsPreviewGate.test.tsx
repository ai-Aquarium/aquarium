// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DELIVERY, NOW, OUTPUT, PROJECT, TAB_PROPS } from "@/components/projects/outputs/fixtures";
import type { ProjectLinkedApp } from "@/types";

import { OutputsTab } from "../tabs/OutputsTab";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ refresh: vi.fn(), push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/projects/expense-app",
}));

afterEach(() => {
  cleanup();
});

const DELIVERED_OUTPUT = OUTPUT({
  id: "out-1",
  title: "Working Expense Tracker web app",
  spec: "Receipt capture, categories, CSV export, and monthly summary chart.",
  status: "delivered",
  deliveries: [
    DELIVERY({
      id: "del-1",
      output_id: "out-1",
      run_id: "run-1",
      link_kind: "url",
      link_ref: "/apps-dev/expense-tracker/",
      label: "Expense Tracker preview",
      delivered_at: NOW - 60,
    }),
  ],
});

function makeProject(linkedApp: ProjectLinkedApp) {
  return PROJECT({
    slug: "expense-app",
    name: "Build Expense Tracker",
    outputs: [DELIVERED_OUTPUT],
    linked_apps: [linkedApp],
  });
}

describe("Project Outputs AppCard and preview-gated Accept", () => {
  it("locks Accept with the amber notice when preview_opened_at is null, and unlocks after Open preview is clicked", () => {
    const project = makeProject({
      name: "expense-tracker",
      display_name: "Expense Tracker",
      preview_path: "/apps-dev/expense-tracker/",
      live_path: null,
      state: "preview",
      can_promote: true,
      preview_opened_at: null,
    });

    render(
      <OutputsTab
        {...TAB_PROPS(project)}
        initialArtifacts={[]}
        fetchImpl={vi.fn()}
      />,
    );

    expect(screen.getByTestId("linked-apps")).toBeTruthy();
    expect(screen.getByText("Expense Tracker")).toBeTruthy();
    expect(screen.getByTestId("preview-gate-notice").textContent).toContain(
      "Open the preview at least once before accepting",
    );

    const acceptBtn = screen.getByRole("button", { name: /^Accept$/i }) as HTMLButtonElement;
    expect(acceptBtn.disabled).toBe(true);
    expect(acceptBtn.getAttribute("data-accept-locked")).toBe("true");

    fireEvent.click(screen.getByRole("link", { name: /Open preview/i }));

    expect(acceptBtn.disabled).toBe(false);
    expect(screen.queryByTestId("preview-gate-notice")).toBeNull();
  });

  it("shows the backend 409 detail message when Accept is rejected by the server", async () => {
    const detail =
      "Open the app preview at /apps-dev/expense-tracker/ in your browser at least once before accepting this output.";
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail }), {
        status: 409,
        headers: { "content-type": "application/json" },
      }),
    );

    const project = makeProject({
      name: "expense-tracker",
      display_name: "Expense Tracker",
      preview_path: "/apps-dev/expense-tracker/",
      live_path: null,
      state: "preview",
      can_promote: true,
      preview_opened_at: "2026-12-24T10:00:00Z",
    });

    render(
      <OutputsTab
        {...TAB_PROPS(project)}
        initialArtifacts={[]}
        fetchImpl={fetchMock}
      />,
    );

    const acceptBtn = screen.getByRole("button", { name: /^Accept$/i }) as HTMLButtonElement;
    expect(acceptBtn.disabled).toBe(false);

    fireEvent.click(acceptBtn);

    await waitFor(() => {
      expect(screen.getByRole("alert").textContent).toContain(detail);
    });
  });
});
