// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ActivityItem } from "@/types";

import { MOCK_NOW } from "./mockData";
import { RunningView } from "./RunningView";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function item(over: Partial<ActivityItem> = {}): ActivityItem {
  return {
    kind: "chat",
    id: "s1",
    name: "Plan the launch",
    started_at: MOCK_NOW / 1000 - 75,
    href: "/chat?session=s1",
    profile: null,
    status: "running",
    ...over,
  };
}

const chipNames = () =>
  screen.getAllByTestId("running-name").map((el) => el.textContent);

describe("RunningView", () => {
  it("is hidden when nothing runs", () => {
    const { container } = render(<RunningView items={[]} now={MOCK_NOW} />);
    expect(container.innerHTML).toBe("");
  });

  it("defensively filters out any item whose status is not running (no waiting chips or amber state)", () => {
    const onlyWaiting = render(
      <RunningView items={[item({ id: "w1", status: "waiting" }), item({ id: "b1", status: "blocked" })]} now={MOCK_NOW} />,
    );
    expect(onlyWaiting.container.innerHTML).toBe("");
    cleanup();

    render(
      <RunningView
        now={MOCK_NOW}
        items={[
          item({ id: "a", name: "Running A" }),
          item({ id: "w", name: "Waiting W", kind: "card", status: "waiting" }),
          item({ id: "b", name: "Running B", kind: "project", count: 3 }),
        ]}
      />,
    );
    expect(chipNames()).toEqual(["Running A", "Running B"]);
    expect(screen.getByTestId("running-count").textContent).toBe("2");
    expect(screen.queryByText(/waiting/i)).toBeNull();
  });

  it("renders kind labels for all known kinds and a generic fallback for unknown kinds", () => {
    render(
      <RunningView
        now={MOCK_NOW}
        items={[
          item({ kind: "chat", id: "1", name: "N1" }),
          item({ kind: "project", id: "2", name: "N2" }),
          item({ kind: "project_run", id: "3", name: "N3" }),
          item({ kind: "card", id: "4", name: "N4" }),
          item({ kind: "cron", id: "5", name: "N5" }),
          item({ kind: "triage", id: "6", name: "N6" }),
          item({ kind: "sync", id: "7", name: "N7" }),
          item({ kind: "site_sync", id: "8", name: "N8" }),
          item({ kind: "future_kind" as ActivityItem["kind"], id: "9", name: "N9" }),
        ]}
      />,
    );
    const labels = screen.getAllByTestId("running-kind").map((el) => el.textContent);
    expect(labels).toEqual([
      "Chat",
      "Project",
      "Project",
      "Card",
      "Cron",
      "Triage",
      "Folder sync",
      "Site sync",
      "Activity",
    ]);
    expect(screen.getByTestId("running-count").textContent).toBe("9");
  });

  it("shows the count badge only when count > 1, and RUNNING count stays the number of chips", () => {
    render(
      <RunningView
        now={MOCK_NOW}
        items={[
          item({ kind: "project", id: "p1", name: "Market research", count: 3, href: "/projects/market-research" }),
          item({ kind: "project", id: "p2", name: "Website relaunch", count: 1, href: "/projects/website-relaunch" }),
          item({ kind: "chat", id: "c1", name: "Quarterly sales" }),
        ]}
      />,
    );
    expect(screen.getByTestId("running-count").textContent).toBe("3");
    const badges = screen.getAllByTestId("running-item-count");
    expect(badges).toHaveLength(1);
    expect(badges[0].textContent).toBe("3 running");
  });

  it("links each chip to its href and renders a plain span when href is null", () => {
    render(
      <RunningView
        now={MOCK_NOW}
        items={[
          item({ kind: "site_sync", id: "s1", name: "Docs portal", href: "/sites/s1", profile: "ops" }),
          item({ kind: "cron", id: "j1", name: "Backup", href: null }),
        ]}
      />,
    );
    const docs = screen.getByText("Docs portal").closest("a")!;
    expect(docs.getAttribute("href")).toBe("/sites/s1");
    expect(docs.getAttribute("title")).toBe("Site sync: Docs portal (ops)");
    expect(docs.textContent).toContain("1m");

    const backup = screen.getByText("Backup");
    expect(backup.closest("a")).toBeNull();
    expect(backup.closest("[title]")?.getAttribute("title")).toBe("Cron: Backup");
  });

  it("dims stale reads while keeping the chips", () => {
    const { container } = render(<RunningView items={[item()]} now={MOCK_NOW} stale />);
    const root = container.querySelector('[data-component="RunningView"]')!;
    expect(root.getAttribute("data-stale")).toBe("true");
    expect(root.className).toContain("opacity-60");
    expect(screen.getByText("Plan the launch")).toBeTruthy();
  });

  it("scrolls sideways with the arrows when the row overflows", () => {
    render(<RunningView items={[item(), item({ id: "s2", name: "Second chat" })]} now={MOCK_NOW} />);
    const list = screen.getByRole("list");
    Object.defineProperty(list, "clientWidth", { configurable: true, value: 200 });
    Object.defineProperty(list, "scrollWidth", { configurable: true, value: 600 });
    const scrollBy = vi.fn();
    (list as HTMLElement & { scrollBy: typeof scrollBy }).scrollBy = scrollBy;
    fireEvent.scroll(list);
    const right = screen.getByLabelText("Scroll running work right") as HTMLButtonElement;
    const left = screen.getByLabelText("Scroll running work left") as HTMLButtonElement;
    expect(right.disabled).toBe(false);
    expect(left.disabled).toBe(true);
    fireEvent.click(right);
    expect(scrollBy).toHaveBeenCalledWith({ left: 160, behavior: "smooth" });
    expect(list.className).toContain("snap-x");
  });

  it("re-measures overflow when an existing chip grows without changing item count", () => {
    let scrollWidth = 180;
    const { rerender } = render(<RunningView items={[item({ name: "Short" })]} now={MOCK_NOW} />);
    const list = screen.getByRole("list");
    Object.defineProperty(list, "clientWidth", { configurable: true, value: 200 });
    Object.defineProperty(list, "scrollWidth", { configurable: true, get: () => scrollWidth });
    fireEvent.scroll(list);
    const right = screen.getByLabelText("Scroll running work right") as HTMLButtonElement;
    expect(right.disabled).toBe(true);

    scrollWidth = 360;
    rerender(<RunningView items={[item({ name: "Much longer running activity name", count: 3 })]} now={MOCK_NOW} />);
    expect(right.disabled).toBe(false);
  });
});
