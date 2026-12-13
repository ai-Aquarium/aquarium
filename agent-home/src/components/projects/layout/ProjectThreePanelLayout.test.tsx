// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  PROJECT_LEFT_SIZE_KEY,
  PROJECT_RIGHT_SIZE_KEY,
  ProjectChatSizeControl,
  ProjectThreePanelLayout,
  type ProjectLeftTab,
  type ProjectPhoneDrawer,
} from "@/components/projects/layout/ProjectThreePanelLayout";
import { useThreePanels } from "@/components/ui/useThreePanels";
import { CardsStep } from "@/components/projects/cards/CardsStep";
import { RunsWorkspace } from "@/components/projects/execution/RunsWorkspace";
import {
  board,
  card,
  playbook,
  project,
  run,
} from "@/components/projects/dashboard/__fixtures__/dashboard";
import { useState } from "react";

vi.mock("next/navigation", () => ({
  usePathname: () => "/projects/monday-digest",
  useRouter: () => ({ refresh: () => {}, push: () => {} }),
}));

function Harness({
  initialTab = "requirements",
  runsCount = 3,
}: {
  initialTab?: ProjectLeftTab;
  runsCount?: number;
}) {
  const [leftTab, setLeftTab] = useState<ProjectLeftTab>(initialTab);
  const [phoneDrawer, setPhoneDrawer] = useState<ProjectPhoneDrawer>(null);
  const panels = useThreePanels({
    leftKey: PROJECT_LEFT_SIZE_KEY,
    rightKey: PROJECT_RIGHT_SIZE_KEY,
  });

  return (
    <ProjectThreePanelLayout
      leftTab={leftTab}
      onSelectLeftTab={setLeftTab}
      leftMeta={{
        requirements: { pill: "2" },
        plan: { pill: "v1" },
        cards: { pill: "4" },
      }}
      leftSize={panels.leftSize}
      onLeftSizeChange={panels.setLeftSize}
      leftBadge={4}
      rightSize={panels.rightSize}
      onRightSizeChange={panels.setRightSize}
      centerMaximized={panels.centerMaximized}
      runsCount={runsCount}
      onRestoreLayout={panels.restoreNormal}
      phoneDrawer={phoneDrawer}
      onPhoneDrawerChange={setPhoneDrawer}
      renderLeft={({ maximized }) => (
        <div
          data-testid="left-body"
          data-tab={leftTab}
          data-maximized={String(maximized)}
        >
          Left:{leftTab}:{maximized ? "full" : "compact"}
        </div>
      )}
      center={
        <div data-testid="center-chat">
          Shared Project Chat
          <ProjectChatSizeControl
            maximized={panels.centerMaximized}
            onMaximizedChange={panels.setCenterMaximized}
          />
        </div>
      }
      renderRight={({ maximized }) => (
        <div data-testid="right-body" data-maximized={String(maximized)}>
          Right:{maximized ? "full" : "compact"}
        </div>
      )}
    />
  );
}

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
});

describe("ProjectThreePanelLayout", () => {
  it("defaults to normal three-panel widths (280px · 1fr · 320px) with tabs and chat", () => {
    const { container } = render(<Harness />);
    const grid = container.querySelector('[data-component="ProjectPanelsGrid"]') as HTMLElement;
    expect(grid.dataset.leftSize).toBe("normal");
    expect(grid.dataset.rightSize).toBe("normal");
    expect(grid.dataset.maximized).toBeUndefined();
    expect(grid.style.gridTemplateColumns).toBe("280px minmax(0,1fr) 320px");
    expect(screen.getByTestId("left-body").dataset.tab).toBe("requirements");
    expect(screen.getByTestId("left-body").dataset.maximized).toBe("false");
    expect(screen.getByTestId("center-chat")).toBeTruthy();
    expect(screen.getByTestId("right-body").dataset.maximized).toBe("false");
  });

  it("switches Requirements / Plan / Cards tabs in the left panel one at a time", () => {
    render(<Harness />);
    fireEvent.click(screen.getByRole("tab", { name: /Plan/i }));
    expect(screen.getByTestId("left-body").dataset.tab).toBe("plan");
    fireEvent.click(screen.getByRole("tab", { name: /Cards/i }));
    expect(screen.getByTestId("left-body").dataset.tab).toBe("cards");
  });

  it("minimizes left and right panels to 48px rails and persists across reloads", () => {
    const first = render(<Harness />);
    fireEvent.click(
      first.container.querySelector('[data-action="collapse-project-steps"]')!,
    );
    const grid1 = first.container.querySelector('[data-component="ProjectPanelsGrid"]') as HTMLElement;
    expect(grid1.style.gridTemplateColumns).toBe("48px minmax(0,1fr) 320px");
    expect(window.localStorage.getItem(PROJECT_LEFT_SIZE_KEY)).toBe("minimized");

    fireEvent.click(
      first.container.querySelector('[data-action="collapse-project-runs"]')!,
    );
    expect(grid1.style.gridTemplateColumns).toBe("48px minmax(0,1fr) 48px");
    expect(window.localStorage.getItem(PROJECT_RIGHT_SIZE_KEY)).toBe("minimized");

    // Reload: both minimized states persist.
    first.unmount();
    const second = render(<Harness />);
    const grid2 = second.container.querySelector('[data-component="ProjectPanelsGrid"]') as HTMLElement;
    expect(grid2.style.gridTemplateColumns).toBe("48px minmax(0,1fr) 48px");

    // Clicking rails restores each side to normal.
    fireEvent.click(
      second.container.querySelector('[data-action="expand-project-steps"]')!,
    );
    expect(grid2.style.gridTemplateColumns).toBe("280px minmax(0,1fr) 48px");
    fireEvent.click(
      second.container.querySelector('[data-action="expand-project-runs"]')!,
    );
    expect(grid2.style.gridTemplateColumns).toBe("280px minmax(0,1fr) 320px");
  });

  it("maximizes left panel with center & right as 48px rails, resets on reload", () => {
    const first = render(<Harness initialTab="cards" />);
    fireEvent.click(
      first.container.querySelector('[data-action="maximize-project-steps"]')!,
    );
    const grid = first.container.querySelector('[data-component="ProjectPanelsGrid"]') as HTMLElement;
    expect(grid.dataset.maximized).toBe("left");
    expect(grid.style.gridTemplateColumns).toBe("minmax(0,1fr) 48px 48px");
    expect(screen.getByTestId("left-body").dataset.maximized).toBe("true");
    // Center chat stays mounted inside the DOM (hidden on lg) so drafts survive.
    expect(screen.getByTestId("center-chat")).toBeTruthy();
    const centerRail = first.container.querySelector('[data-action="restore-layout"]');
    expect(centerRail).not.toBeNull();
    // Clicking the center rail restores normal layout.
    fireEvent.click(centerRail!);
    expect(grid.dataset.maximized).toBeUndefined();
    expect(grid.style.gridTemplateColumns).toBe("280px minmax(0,1fr) 320px");

    // Re-maximize and simulate reload: maximized state resets to normal.
    fireEvent.click(
      first.container.querySelector('[data-action="maximize-project-steps"]')!,
    );
    expect(grid.dataset.maximized).toBe("left");
    first.unmount();
    const second = render(<Harness initialTab="cards" />);
    const grid2 = second.container.querySelector('[data-component="ProjectPanelsGrid"]') as HTMLElement;
    expect(grid2.dataset.maximized).toBeUndefined();
    expect(grid2.style.gridTemplateColumns).toBe("280px minmax(0,1fr) 320px");
  });

  it("maximizes right panel with left & center as 48px rails, restoring when left rail is clicked", () => {
    const { container } = render(<Harness />);
    fireEvent.click(
      container.querySelector('[data-action="maximize-project-runs"]')!,
    );
    const grid = container.querySelector('[data-component="ProjectPanelsGrid"]') as HTMLElement;
    expect(grid.dataset.maximized).toBe("right");
    expect(grid.style.gridTemplateColumns).toBe("48px 48px minmax(0,1fr)");
    expect(screen.getByTestId("right-body").dataset.maximized).toBe("true");
    // Clicking left rail restores the 3-panel normal layout.
    fireEvent.click(
      container.querySelector('[data-action="expand-project-steps"]')!,
    );
    expect(grid.dataset.maximized).toBeUndefined();
    expect(grid.style.gridTemplateColumns).toBe("280px minmax(0,1fr) 320px");
  });

  it("maximizes the middle chat with both side panels as 48px rails and restores it", () => {
    const first = render(<Harness />);
    const grid = first.container.querySelector('[data-component="ProjectPanelsGrid"]') as HTMLElement;
    const restore = first.container.querySelector('[data-action="restore-project-chat"]') as HTMLButtonElement;
    expect(restore.disabled).toBe(true);
    fireEvent.click(first.container.querySelector('[data-action="maximize-project-chat"]')!);
    expect(grid.dataset.maximized).toBe("center");
    expect(grid.style.gridTemplateColumns).toBe("48px minmax(0,1fr) 48px");
    expect(screen.getByTestId("center-chat")).toBeTruthy();
    expect(first.container.querySelector('[data-action="restore-layout"]')).toBeNull();
    expect(window.localStorage.getItem(PROJECT_LEFT_SIZE_KEY)).toBeNull();

    // ‹ restores the normal three-column layout.
    fireEvent.click(first.container.querySelector('[data-action="restore-project-chat"]')!);
    expect(grid.dataset.maximized).toBeUndefined();
    expect(grid.style.gridTemplateColumns).toBe("280px minmax(0,1fr) 320px");

    // A side rail also restores, and maximizing a side panel clears the chat's maximize.
    fireEvent.click(first.container.querySelector('[data-action="maximize-project-chat"]')!);
    fireEvent.click(first.container.querySelector('[data-action="expand-project-runs"]')!);
    expect(grid.style.gridTemplateColumns).toBe("280px minmax(0,1fr) 320px");
    fireEvent.click(first.container.querySelector('[data-action="maximize-project-chat"]')!);
    fireEvent.click(first.container.querySelector('[data-action="expand-project-steps"]')!);
    fireEvent.click(first.container.querySelector('[data-action="maximize-project-steps"]')!);
    expect(grid.dataset.maximized).toBe("left");

    // Not persisted: a reload comes back normal.
    first.unmount();
    const second = render(<Harness />);
    const grid2 = second.container.querySelector('[data-component="ProjectPanelsGrid"]') as HTMLElement;
    expect(grid2.dataset.maximized).toBeUndefined();
  });

  it("opens and closes phone full-screen drawers for Project steps and Runs", () => {
    const { container } = render(<Harness />);
    fireEvent.click(container.querySelector('[data-action="open-project-steps"]')!);
    expect(
      container.querySelector('[data-component="ProjectStepsDrawer"]'),
    ).not.toBeNull();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(
      container.querySelector('[data-component="ProjectStepsDrawer"]'),
    ).toBeNull();

    fireEvent.click(container.querySelector('[data-action="open-project-runs"]')!);
    const runsDrawer = container.querySelector(
      '[data-component="ProjectRunsDrawer"]',
    );
    expect(runsDrawer).not.toBeNull();
    fireEvent.click(
      container.querySelector('[data-action="close-projectrunsdrawer"]')!,
    );
    expect(
      container.querySelector('[data-component="ProjectRunsDrawer"]'),
    ).toBeNull();
  });
});

describe("Compact vs maximized content modes", () => {
  const baseProps = {
    project: project({
      runs: [
        run({ run_no: 2, status: "done", score_user: 5 }),
        run({ run_no: 1, status: "done", score_user: 4 }),
      ],
    }),
    board: board(
      card({
        id: "t1",
        ref: "T-1",
        title: "Scan inbox",
        status: "in_progress",
        assignee: "hermes",
        current_step_key: "scan",
        pending_approvals: [],
      }),
    ),
    playbook: playbook(),
    directives: null,
    doctor: null,
    callerUserId: "leo",
    canLead: true,
    readiness: [],
    runnable: true,
    onNavigate: () => {},
    onChangeRequest: () => {},
  };

  it("CardsStep shows compact list in normal mode and Kanban/Graph when maximized", () => {
    const onMaximize = vi.fn();
    const { container, rerender } = render(
      <CardsStep {...baseProps} compact onMaximize={onMaximize} />,
    );
    expect(container.querySelector('[data-testid="cards-compact-list"]')).not.toBeNull();
    expect(container.querySelector('[data-testid="cards-kanban"]')).toBeNull();
    fireEvent.click(container.querySelector('[data-action="maximize-cards"]')!);
    expect(onMaximize).toHaveBeenCalledTimes(1);

    rerender(<CardsStep {...baseProps} compact={false} onMaximize={onMaximize} />);
    expect(container.querySelector('[data-testid="cards-kanban"]')).not.toBeNull();
    expect(container.querySelector('[data-testid="cards-compact-list"]')).toBeNull();
  });

  it("RunsWorkspace shows compact list in normal mode and maximizes when a run is picked", () => {
    const onMaximize = vi.fn();
    const { container, rerender } = render(
      <RunsWorkspace {...baseProps} compact onMaximize={onMaximize} />,
    );
    expect(container.querySelector('[data-component="RunListRail"]')).not.toBeNull();
    expect(container.querySelector('[data-component="RunDetail"]')).toBeNull();
    const firstRunBtn = container.querySelector('[data-component="RunListRow"] button')!;
    fireEvent.click(firstRunBtn);
    expect(onMaximize).toHaveBeenCalledTimes(1);

    rerender(<RunsWorkspace {...baseProps} compact={false} onMaximize={onMaximize} />);
    expect(container.querySelector('[data-component="RunDetail"]')).not.toBeNull();
  });
});
