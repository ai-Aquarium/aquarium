// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { PinnedProject } from "@/types";

const pins = vi.hoisted(() => ({
  state: { pins: [] as string[], projects: [] as PinnedProject[], available: true },
}));

vi.mock("@/components/landing/topbar", () => ({
  TopBarView: () => <div data-component="TopBar" />,
  ProjectsView: ({ projects }: { projects: PinnedProject[] }) =>
    projects.length ? <div data-component="ProjectsView">{projects.map((p) => p.ref).join(",")}</div> : null,
}));
vi.mock("@/components/projects/useProjectPins", () => ({
  useProjectPins: () => ({ ...pins.state, loaded: true, refresh: async () => {} }),
}));
vi.mock("@/components/landing/work", () => ({ NeedsYouPanel: () => null }));
vi.mock("@/components/landing/work/NeedsYouPanel", () => ({
  needsYouCount: () => 0,
  tallyOf: () => ({}),
}));
vi.mock("@/components/suggested-tasks/useSuggestedTasks", () => ({ useSuggestedTasks: () => null }));
vi.mock("@/components/ui/useActivityFinished", () => ({ useActivityFinished: () => [] }));
vi.mock("@/components/ui/useActivityRunning", () => ({ useActivityRunning: () => ({ items: [] }) }));
vi.mock("@/components/ui/useStatusSummary", () => ({ useStatusSummary: () => null }));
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

import { ShellTopBar } from "./ShellTopBar";

const p8 = { id: "p_1", slug: "bm", name: "BM Daily report", ref: "P8" } as PinnedProject;

describe("ShellTopBar pinned projects", () => {
  afterEach(cleanup);
  beforeEach(() => {
    pins.state = { pins: ["p_1"], projects: [p8], available: true };
  });

  it("shows the pinned Projects bar under the top bar on inner pages", () => {
    const { container } = render(<ShellTopBar />);
    expect(screen.getByText("P8")).toBeTruthy();
    const bars = [...container.querySelectorAll("[data-component]")].map((el) => el.getAttribute("data-component"));
    expect(bars.indexOf("TopBar")).toBeLessThan(bars.indexOf("ProjectsView"));
  });

  it("hides it in the phone chat layout", () => {
    const { container } = render(<ShellTopBar compact />);
    expect(container.querySelector('[data-component="ProjectsView"]')).toBeNull();
  });

  it("shows nothing when the pins API is not deployed", () => {
    pins.state = { pins: [], projects: [p8], available: false };
    const { container } = render(<ShellTopBar />);
    expect(container.querySelector('[data-component="ProjectsView"]')).toBeNull();
  });
});
