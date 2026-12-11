// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { LandingLayout } from "./LandingLayout";
import {
  CHATS_SIZE_KEY,
  LEGACY_CHATS_KEY,
  LEGACY_TASKS_KEY,
  TASKS_SIZE_KEY,
  useLandingPanels,
} from "./useLandingPanels";

afterEach(() => {
  cleanup();
  window.localStorage.clear();
});

function Harness({
  chatsBadge = undefined,
  tasksBadge = null,
  tasksUrgent = false,
}: {
  chatsBadge?: number | null;
  tasksBadge?: number | null;
  tasksUrgent?: boolean;
}) {
  const panels = useLandingPanels();
  return (
    <LandingLayout
      topBar={<div />}
      sidebar={<p>chat list</p>}
      main={<p>composer</p>}
      aside={<p>needs you list</p>}
      chats={{
        size: panels.chatsSize,
        onSizeChange: panels.setChatsSize,
        badge: chatsBadge,
      }}
      tasks={{
        size: panels.tasksSize,
        onSizeChange: panels.setTasksSize,
        badge: tasksBadge,
        badgeUrgent: tasksUrgent,
      }}
      onRestoreLayout={panels.restoreNormal}
    />
  );
}

const grid = () => document.querySelector<HTMLElement>("[data-component=LandingLayout] > div:nth-child(2)")!;
const sidebar = () => document.querySelector<HTMLElement>('[data-component="landing-sidebar"]')!;
const aside = () => document.querySelector<HTMLElement>('[data-component="landing-aside"]')!;
const mainEl = () => document.querySelector<HTMLElement>('[data-component="landing-main"]')!;

describe("LandingLayout three-state panels", () => {
  it("collapses the chats panel to a rail, gives the centre the space, and expands it again", () => {
    render(<Harness />);
    expect(grid().style.gridTemplateColumns).toBe("280px minmax(0,1fr) 320px");
    fireEvent.click(screen.getByRole("button", { name: "Collapse chats panel" }));
    expect(sidebar().hidden).toBe(true);
    expect(grid().style.gridTemplateColumns).toBe("48px minmax(0,1fr) 320px");
    expect(window.localStorage.getItem(CHATS_SIZE_KEY)).toBe("minimized");
    const expand = screen.getByRole("button", { name: "Expand chats panel" });
    expect(expand.getAttribute("title")).toBe("Expand chats panel");
    expect(expand.getAttribute("aria-expanded")).toBe("false");
    expect(expand.getAttribute("aria-controls")).toBe("landing-sidebar");
    fireEvent.click(expand);
    expect(sidebar().hidden).toBe(false);
    expect(screen.queryByRole("button", { name: "Expand chats panel" })).toBeNull();
    expect(window.localStorage.getItem(CHATS_SIZE_KEY)).toBe("normal");
  });

  it("collapses the Needs you / tasks panel independently", () => {
    render(<Harness />);
    fireEvent.click(screen.getByRole("button", { name: "Collapse Needs you and tasks panel" }));
    expect(aside().hidden).toBe(true);
    expect(sidebar().hidden).toBe(false);
    expect(grid().style.gridTemplateColumns).toBe("280px minmax(0,1fr) 48px");
    fireEvent.click(screen.getByRole("button", { name: "Expand Needs you and tasks panel" }));
    expect(aside().hidden).toBe(false);
  });

  it("maximizes the left chats panel, turns centre and right into 48px rails, and steps back via <", () => {
    render(<Harness tasksBadge={9} />);
    const maxBtn = screen.getByRole("button", { name: "Maximize chats panel" });
    fireEvent.click(maxBtn);

    expect(grid().style.gridTemplateColumns).toBe("minmax(0,1fr) 48px 48px");
    expect(grid().getAttribute("data-maximized")).toBe("chats");
    expect(sidebar().hidden).toBe(false);
    expect(aside().hidden).toBe(true);
    expect(mainEl().className).toContain("lg:hidden");

    // At maximized, the bigger arrow is disabled and the smaller arrow restores normal.
    expect(screen.getByRole("button", { name: "Maximize chats panel" }).hasAttribute("disabled")).toBe(true);
    const restoreBtn = screen.getByRole("button", { name: "Restore chats panel" });
    expect(restoreBtn.hasAttribute("disabled")).toBe(false);

    // Centre Chat rail and right Needs-you rail with badge are both rendered.
    const centreRail = screen.getByRole("button", { name: "Restore normal layout" });
    expect(centreRail.getAttribute("aria-controls")).toBe("landing-main");
    expect(centreRail.textContent).toContain("Chat");
    const tasksRail = screen.getByRole("button", { name: "Expand Needs you and tasks panel, 9 need you" });
    expect(tasksRail.querySelector('[data-slot="rail-badge"]')?.textContent).toBe("9");

    // Stepping smaller restores normal layout.
    fireEvent.click(restoreBtn);
    expect(grid().style.gridTemplateColumns).toBe("280px minmax(0,1fr) 320px");
    expect(aside().hidden).toBe(false);
    expect(mainEl().className).not.toContain("lg:hidden");
  });

  it("maximizes the right Needs you panel, turns left and centre into 48px rails, and steps back via >", () => {
    render(<Harness chatsBadge={12} />);
    fireEvent.click(screen.getByRole("button", { name: "Maximize Needs you and tasks panel" }));

    expect(grid().style.gridTemplateColumns).toBe("48px 48px minmax(0,1fr)");
    expect(grid().getAttribute("data-maximized")).toBe("tasks");
    expect(aside().hidden).toBe(false);
    expect(sidebar().hidden).toBe(true);
    expect(
      screen.getByRole("button", { name: "Maximize Needs you and tasks panel" }).hasAttribute("disabled"),
    ).toBe(true);

    const chatsRail = screen.getByRole("button", { name: "Expand chats panel, 12 incomings waiting" });
    expect(chatsRail.querySelector('[data-slot="rail-badge"]')?.textContent).toBe("12");

    fireEvent.click(screen.getByRole("button", { name: "Restore Needs you and tasks panel" }));
    expect(grid().style.gridTemplateColumns).toBe("280px minmax(0,1fr) 320px");
    expect(sidebar().hidden).toBe(false);
  });

  it("restores the normal layout when clicking either the centre rail or the other side rail", () => {
    render(<Harness tasksBadge={5} />);

    // Maximize chats → click centre rail.
    fireEvent.click(screen.getByRole("button", { name: "Maximize chats panel" }));
    fireEvent.click(screen.getByRole("button", { name: "Restore normal layout" }));
    expect(grid().style.gridTemplateColumns).toBe("280px minmax(0,1fr) 320px");

    // Maximize chats → click right rail.
    fireEvent.click(screen.getByRole("button", { name: "Maximize chats panel" }));
    fireEvent.click(screen.getByRole("button", { name: "Expand Needs you and tasks panel, 5 need you" }));
    expect(grid().style.gridTemplateColumns).toBe("280px minmax(0,1fr) 320px");

    // Maximize tasks → click left rail.
    fireEvent.click(screen.getByRole("button", { name: "Maximize Needs you and tasks panel" }));
    fireEvent.click(screen.getByRole("button", { name: "Expand chats panel" }));
    expect(grid().style.gridTemplateColumns).toBe("280px minmax(0,1fr) 320px");
  });

  it("shows the needs-you count on the collapsed tasks rail and hides it at zero", () => {
    const { rerender } = render(<Harness tasksBadge={7} />);
    fireEvent.click(screen.getByRole("button", { name: "Collapse Needs you and tasks panel" }));
    const rail = screen.getByRole("button", { name: "Expand Needs you and tasks panel, 7 need you" });
    expect(rail.textContent).toContain("Needs you");
    expect(rail.querySelector('[data-slot="rail-badge"]')?.textContent).toBe("7");

    rerender(<Harness tasksBadge={0} />);
    const zeroRail = screen.getByRole("button", { name: "Expand Needs you and tasks panel" });
    expect(zeroRail.querySelector('[data-slot="rail-badge"]')).toBeNull();
  });

  it("migrates legacy boolean localStorage keys on load", () => {
    window.localStorage.setItem(LEGACY_CHATS_KEY, "1");
    window.localStorage.setItem(LEGACY_TASKS_KEY, "1");
    render(<Harness />);
    expect(sidebar().hidden).toBe(true);
    expect(aside().hidden).toBe(true);
    expect(grid().style.gridTemplateColumns).toBe("48px minmax(0,1fr) 48px");

    // Expanding writes the new key and clears the legacy key.
    fireEvent.click(screen.getByRole("button", { name: "Expand chats panel" }));
    expect(window.localStorage.getItem(CHATS_SIZE_KEY)).toBe("normal");
    expect(window.localStorage.getItem(LEGACY_CHATS_KEY)).toBeNull();
  });

  it("restores minimized state across reloads but resets maximized to normal on load", () => {
    const { unmount } = render(<Harness />);
    fireEvent.click(screen.getByRole("button", { name: "Maximize chats panel" }));
    expect(grid().style.gridTemplateColumns).toBe("minmax(0,1fr) 48px 48px");
    unmount();

    // Fresh mount (simulates reload): maximized resets to normal.
    render(<Harness />);
    expect(grid().style.gridTemplateColumns).toBe("280px minmax(0,1fr) 320px");
    expect(window.localStorage.getItem(CHATS_SIZE_KEY)).toBe("normal");

    // Even if `"maximized"` is manually stored, it falls back to normal.
    cleanup();
    window.localStorage.setItem(TASKS_SIZE_KEY, "maximized");
    render(<Harness />);
    expect(grid().style.gridTemplateColumns).toBe("280px minmax(0,1fr) 320px");
  });

  it("allows only one panel to be maximized at a time", () => {
    function SwitchHarness() {
      const panels = useLandingPanels();
      return (
        <>
          <button type="button" onClick={() => panels.setChatsSize("maximized")}>
            Force max chats
          </button>
          <button type="button" onClick={() => panels.setTasksSize("maximized")}>
            Force max tasks
          </button>
          <LandingLayout
            topBar={<div />}
            sidebar={<p>chat list</p>}
            main={<p>composer</p>}
            aside={<p>needs you list</p>}
            chats={{ size: panels.chatsSize, onSizeChange: panels.setChatsSize }}
            tasks={{ size: panels.tasksSize, onSizeChange: panels.setTasksSize }}
            onRestoreLayout={panels.restoreNormal}
          />
        </>
      );
    }
    render(<SwitchHarness />);
    fireEvent.click(screen.getByRole("button", { name: "Force max chats" }));
    expect(grid().getAttribute("data-maximized")).toBe("chats");
    expect(grid().style.gridTemplateColumns).toBe("minmax(0,1fr) 48px 48px");

    fireEvent.click(screen.getByRole("button", { name: "Force max tasks" }));
    expect(grid().getAttribute("data-maximized")).toBe("tasks");
    expect(grid().style.gridTemplateColumns).toBe("48px 48px minmax(0,1fr)");
    expect(sidebar().hidden).toBe(true);
    expect(aside().hidden).toBe(false);
  });

  it("unmaximize preserves a previously minimized preference on the other panel", () => {
    window.localStorage.setItem(TASKS_SIZE_KEY, "minimized");
    function UnmaxHarness() {
      const panels = useLandingPanels();
      return (
        <>
          <button type="button" onClick={() => panels.unmaximize()}>
            Unmaximize
          </button>
          <LandingLayout
            topBar={<div />}
            sidebar={<p>chat list</p>}
            main={<p>composer</p>}
            aside={<p>needs you list</p>}
            chats={{ size: panels.chatsSize, onSizeChange: panels.setChatsSize }}
            tasks={{ size: panels.tasksSize, onSizeChange: panels.setTasksSize }}
            onRestoreLayout={panels.restoreNormal}
          />
        </>
      );
    }
    render(<UnmaxHarness />);
    expect(grid().style.gridTemplateColumns).toBe("280px minmax(0,1fr) 48px");
    fireEvent.click(screen.getByRole("button", { name: "Maximize chats panel" }));
    expect(grid().style.gridTemplateColumns).toBe("minmax(0,1fr) 48px 48px");

    fireEvent.click(screen.getByRole("button", { name: "Unmaximize" }));
    expect(grid().style.gridTemplateColumns).toBe("280px minmax(0,1fr) 48px");
    expect(window.localStorage.getItem(TASKS_SIZE_KEY)).toBe("minimized");
  });
});
