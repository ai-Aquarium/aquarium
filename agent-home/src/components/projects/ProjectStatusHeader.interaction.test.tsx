// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  usePathname: () => "/projects/mou-set",
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }),
}));

import {
  NOW,
  board,
  delivery,
  output,
  playbook,
  project,
  run,
} from "@/components/projects/dashboard/__fixtures__/dashboard";
import { nextAction } from "@/components/projects/dashboard/nextAction";
import {
  ProjectStatusHeader,
  STATUS_OPEN_KEY,
} from "@/components/projects/ProjectStatusHeader";
import type { ReadinessItem } from "@/components/projects/readiness";
import type { ProjectTab } from "@/components/projects/tabs/types";
import type { ProjectDetail } from "@/types";

afterEach(() => {
  cleanup();
  window.localStorage.clear();
});

const ITEM = (
  key: ReadinessItem["key"],
  ok: boolean,
  extra: Partial<ReadinessItem> = {},
): ReadinessItem => ({
  key,
  label: `item-${key}`,
  ok,
  hint: `fix ${key}`,
  anchor: `?tab=${key}`,
  ...extra,
});

function renderHeader(opts: {
  p?: ProjectDetail;
  readiness?: ReadinessItem[];
  findings?: { code: string; severity: string; text: string }[];
  onNavigate?: (tab: ProjectTab) => void;
  onReveal?: (item: ReadinessItem) => void;
} = {}) {
  const p = opts.p ?? project({ links: {}, runs: [run({ run_no: 1, status: "done" })] });
  const readiness = opts.readiness ?? [ITEM("outputs", true), ITEM("plan", true)];
  const runnable = readiness.every((item) => item.ok);
  const b = board();
  const action = nextAction(p, b, readiness, playbook(), NOW, true);
  return render(
    <ProjectStatusHeader
      project={p}
      board={b}
      action={action}
      readiness={readiness}
      runnable={runnable}
      findings={opts.findings ?? []}
      canLead
      canAct
      onNavigate={opts.onNavigate ?? vi.fn()}
      onReveal={opts.onReveal ?? vi.fn()}
      onChangeRequest={vi.fn()}
    />,
  );
}

describe("ProjectStatusHeader", () => {
  it("starts folded with steps and next action visible and details hidden", () => {
    const p = project({
      links: {},
      runs: [run({ run_no: 12, status: "running", ended_at: null }), run({ run_no: 11 })],
      outputs: [
        output({
          title: "Auction workbook",
          status: "delivered",
          delivered_at: NOW,
          deliveries: [delivery(11, NOW - 600)],
        }),
      ],
    });
    renderHeader({
      p,
      readiness: [ITEM("outputs", false), ITEM("plan", true)],
    });

    const aside = document.querySelector('[data-component="ProjectStatus"]')!;
    expect(aside.getAttribute("data-open")).toBe("false");

    // Five-stop track always renders in the folded header.
    const steps = document.querySelector('[data-component="JourneySteps"]')!;
    expect(steps.textContent).toContain("Brief");
    expect(steps.textContent).toContain("Questions");
    expect(steps.textContent).toContain("Plan");
    expect(steps.textContent).toContain("Run 12");
    expect(steps.textContent).toContain("Review");

    // Toggle starts collapsed.
    const toggle = screen.getByRole("button", { name: "Show status details" });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(toggle.textContent).toContain("Details");

    // Expanded body (RunsStrip, LiveStatusBar, ReadinessChecklist, OlderRunOutputs) is hidden.
    const details = document.querySelector(
      '[data-component="ProjectStatusDetails"]',
    ) as HTMLElement;
    expect(details.hidden).toBe(true);
    expect(details.querySelector('[data-component="RunsStrip"]')).toBeTruthy();
    expect(details.querySelector('[data-component="LiveStatusBar"]')).toBeTruthy();
    expect(details.querySelector('[data-component="ReadinessChecklist"]')).toBeTruthy();
    expect(details.querySelector('[data-component="OlderRunOutputs"]')).toBeTruthy();

    // The Run chip does NOT appear inside the folded JourneyBar.
    const bar = document.querySelector('[data-component="JourneyBar"]')!;
    expect(bar.querySelector('[data-component="RunsStrip"]')).toBeNull();
  });

  it("expands in place and persists the open/closed choice in localStorage", () => {
    const first = renderHeader({
      readiness: [ITEM("outputs", false), ITEM("plan", true)],
    });

    const toggle = screen.getByRole("button", { name: "Show status details" });
    fireEvent.click(toggle);

    const aside = document.querySelector('[data-component="ProjectStatus"]')!;
    const details = document.querySelector(
      '[data-component="ProjectStatusDetails"]',
    ) as HTMLElement;
    expect(aside.getAttribute("data-open")).toBe("true");
    expect(details.hidden).toBe(false);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(toggle.textContent).toContain("Hide details");
    expect(window.localStorage.getItem(STATUS_OPEN_KEY)).toBe("open");

    // Remounting remembers the expanded choice.
    first.unmount();
    const second = renderHeader({
      readiness: [ITEM("outputs", false), ITEM("plan", true)],
    });
    expect(
      document
        .querySelector('[data-component="ProjectStatus"]')!
        .getAttribute("data-open"),
    ).toBe("true");
    expect(
      (
        document.querySelector(
          '[data-component="ProjectStatusDetails"]',
        ) as HTMLElement
      ).hidden,
    ).toBe(false);

    // Folding back persists "closed".
    fireEvent.click(screen.getByRole("button", { name: "Hide status details" }));
    expect(window.localStorage.getItem(STATUS_OPEN_KEY)).toBe("closed");
    expect(
      (
        document.querySelector(
          '[data-component="ProjectStatusDetails"]',
        ) as HTMLElement
      ).hidden,
    ).toBe(true);
    second.unmount();
  });

  it("omits the readiness card when every precondition holds and there are no findings", () => {
    renderHeader({
      readiness: [ITEM("outputs", true), ITEM("plan", true)],
      findings: [],
    });
    expect(document.querySelector('[data-component="ProjectDetails"]')).toBeNull();
    expect(document.querySelector('[data-component="ReadinessChecklist"]')).toBeNull();
  });
});
