// @vitest-environment jsdom
import { cleanup, fireEvent, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ProjectBoardTask, ScheduledItem } from "@/types";

import { BoardTableView } from "./board/BoardTableView";
import { ScheduleCalendarView } from "./ScheduleCalendarView";

describe("BoardTableView & ScheduleCalendarView", () => {
  afterEach(() => cleanup());

  it("renders tasks in BoardTableView and supports sorting by title", () => {
    const tasks = [
      { id: "t-2", title: "Zebra task", column: "ready", assignee: "hermes" },
      { id: "t-1", title: "Alpha task", column: "in_progress", assignee: "alice" },
    ] as unknown as ProjectBoardTask[];

    const { getByRole, container } = render(
      <BoardTableView slug="demo" tasks={tasks} cardRuns={{ "t-1": 4 }} />,
    );

    fireEvent.click(getByRole("button", { name: /Card/ }));
    const links = Array.from(container.querySelectorAll("tbody a")).map((a) => a.textContent);
    expect(links).toEqual(["Alpha task", "Zebra task"]);
    expect(container.textContent).toContain("#4");
  });

  it("groups upcoming scheduled jobs into 7-day calendar buckets and handles click", () => {
    const base = new Date(2026, 11, 27, 9, 0, 0).getTime();
    const todayIso = new Date(2026, 11, 27, 14, 30, 0).toISOString();
    const laterIso = new Date(2027, 0, 15, 9, 0, 0).toISOString();

    const jobs = [
      {
        id: "j-1",
        kind: "job",
        name: "Morning Digest",
        schedule: "0 9 * * *",
        next_run_at: todayIso,
        paused: false,
      },
      {
        id: "j-2",
        kind: "job",
        name: "Monthly Audit",
        schedule: "0 9 15 * *",
        next_run_at: laterIso,
        paused: false,
      },
    ] as unknown as ScheduledItem[];

    const onSelect = vi.fn();
    const { getByText } = render(
      <ScheduleCalendarView jobs={jobs} now={base} onSelectJob={onSelect} />,
    );

    expect(getByText("Today")).toBeTruthy();
    fireEvent.click(getByText("Morning Digest"));
    expect(onSelect).toHaveBeenCalledWith("j-1");
    expect(getByText("Monthly Audit")).toBeTruthy();
  });
});
