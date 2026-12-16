// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { mockActivity, mockStatus } from "@/components/landing/topbar/mockData";
import type { PinnedProject, Tool } from "@/types";

const state = vi.hoisted(() => ({
  projects: { pins: [] as string[], projects: [] as unknown[], available: true },
  tools: { pins: [] as string[], available: true },
  running: [] as unknown[],
}));

vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: vi.fn(), refresh: vi.fn(), push: vi.fn() }) }));
vi.mock("@/components/landing/topbar/ProjectsView", () => ({
  ProjectsView: ({ projects, editPins = true }: { projects: PinnedProject[]; editPins?: boolean }) => (
    <div data-component="ProjectsView" data-edit-pins={String(editPins)}>
      {projects.map((p) => p.ref).join(",")}
    </div>
  ),
}));
vi.mock("@/components/landing/topbar/ToolsView", () => ({
  ToolsView: ({ tools, health }: { tools: Tool[]; health?: Record<string, unknown> }) => (
    <div data-component="ToolsView" data-health={health ? Object.keys(health).join(",") : ""}>
      {tools.map((t) => t.id).join(",")}
    </div>
  ),
}));
vi.mock("@/components/projects/useProjectPins", () => ({
  useProjectPins: () => ({ ...state.projects, loaded: true, refresh: async () => {} }),
}));
vi.mock("@/components/tools/useToolPins", () => ({
  useToolPins: () => ({ ...state.tools, loaded: true, refresh: async () => {} }),
}));
vi.mock("@/components/landing/work", () => ({ NeedsYouPanel: () => null }));
vi.mock("@/components/landing/work/NeedsYouPanel", () => ({
  needsYouCount: () => 0,
  tallyOf: () => ({}),
}));
vi.mock("@/components/suggested-tasks/useSuggestedTasks", () => ({ useSuggestedTasks: () => null }));
vi.mock("@/components/ui/useActivityFinished", () => ({
  useActivityFinished: () => ({ items: [], now: Date.now(), stale: false }),
}));
vi.mock("@/components/ui/useActivityRunning", async (orig) => ({
  ...(await orig<object>()),
  useActivityRunning: () => ({ ...mockActivity(), items: state.running }),
}));
vi.mock("@/components/ui/useStatusSummary", async (orig) => ({
  ...(await orig<object>()),
  useStatusSummary: () => mockStatus(),
}));
vi.mock("@/lib/landing/needsYou", () => ({
  useNeedsYou: () => ({
    items: [],
    count: 0,
    newIds: [],
    loading: false,
    stale: false,
    refresh: () => {},
    markSeen: () => {},
    bySeverity: { blocking: 0 },
  }),
}));

import { ShellTopBar, ShellTopBarProvider, ShellTopBarStrips } from "./ShellTopBar";

const p8 = { id: "p_1", slug: "bm", name: "BM Daily report", ref: "P8" } as PinnedProject;
const app = { id: "app-1", hosting: "local", kind: "app" } as unknown as Tool;

function Shell(props: { hideProjectsPage?: boolean; hideTools?: boolean; compact?: boolean }) {
  return (
    <ShellTopBarProvider hideProjectsPage={props.hideProjectsPage} hideTools={props.hideTools}>
      <ShellTopBar compact={props.compact} />
      <ShellTopBarStrips compact={props.compact} />
    </ShellTopBarProvider>
  );
}

const toggle = () => screen.queryByRole("button", { name: /running, finished and pinned bars/ });

describe("ShellTopBar bars on inner pages", () => {
  afterEach(() => {
    cleanup();
    localStorage.clear();
    vi.unstubAllGlobals();
  });
  beforeEach(() => {
    state.projects = { pins: ["p_1"], projects: [p8], available: true };
    state.tools = { pins: [], available: true };
    state.running = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ tools: [app], health: { "app-1": { runtime_state: "running" } } }), { status: 200 })),
    );
  });

  it("starts collapsed and the tab under the logo expands and collapses the bars", () => {
    const { container } = render(<Shell />);
    expect(container.querySelector('[data-component="ProjectsView"]')).toBeNull();
    const tab = toggle()!;
    expect(tab.getAttribute("aria-expanded")).toBe("false");
    expect(tab.textContent).toBe("▾");
    expect(tab.closest('[data-testid="top-bar-row"]')).toBeTruthy();
    expect(tab.getAttribute("data-appmcp-hint")).toBeTruthy();
    fireEvent.click(tab);
    expect(screen.getByText("P8")).toBeTruthy();
    expect(toggle()!.getAttribute("aria-expanded")).toBe("true");
    expect(toggle()!.textContent).toBe("▴");
    fireEvent.click(toggle()!);
    expect(container.querySelector('[data-component="ProjectsView"]')).toBeNull();
  });

  it("renders the bars outside the sticky menu row", () => {
    localStorage.setItem("agent-home.top-bars.inner", "1");
    const { container } = render(<Shell />);
    const bar = container.querySelector('[data-component="ProjectsView"]')!;
    expect(bar.closest('[data-component="ShellTopBarStrips"]')).toBeTruthy();
    expect(bar.closest('[data-component="TopBar"]')).toBeNull();
  });

  it("keeps the bars in the desktop chat layout", () => {
    localStorage.setItem("agent-home.top-bars.inner", "1");
    render(<Shell compact />);
    expect(screen.getByText("P8")).toBeTruthy();
  });

  it("has no tab when every bar is empty", () => {
    state.projects = { pins: [], projects: [], available: true };
    render(<Shell />);
    expect(toggle()).toBeNull();
  });

  it("shows the tab for running work alone", () => {
    state.projects = { pins: [], projects: [], available: false };
    state.running = mockActivity().items.filter((i) => i.status === "running");
    expect(state.running.length).toBeGreaterThan(0);
    render(<Shell />);
    expect(toggle()).toBeTruthy();
  });

  it("drops Edit pins when the role can't open the Projects page", () => {
    localStorage.setItem("agent-home.top-bars.inner", "1");
    const { container } = render(<Shell hideProjectsPage />);
    expect(container.querySelector('[data-component="ProjectsView"]')!.getAttribute("data-edit-pins")).toBe("false");
  });

  it("shows pinned apps on inner pages, unless Tools is hidden for the role", async () => {
    localStorage.setItem("agent-home.top-bars.inner", "1");
    state.tools = { pins: ["app-1"], available: true };
    const { container, unmount } = render(<Shell />);
    await waitFor(() => expect(container.querySelector('[data-component="ToolsView"]')?.textContent).toBe("app-1"));
    expect(container.querySelector('[data-component="ToolsView"]')!.getAttribute("data-health")).toBe("app-1");
    unmount();
    const hidden = render(<Shell hideTools />);
    expect(hidden.container.querySelector('[data-component="ToolsView"]')).toBeNull();
  });
});
