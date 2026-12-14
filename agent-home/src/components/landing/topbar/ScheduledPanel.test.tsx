// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import landing from "@/i18n/messages/en/landing.json";
import { createTranslator } from "@/i18n/translate";
import type { ScheduledItem } from "@/types";

import { MOCK_NOW } from "./mockData";
import { ScheduledButton, scheduledTooltip } from "./ScheduledButton";
import { ScheduledPanelBody } from "./ScheduledPanel";
import { fmtAgo, fmtNextRun, fmtPausedSince, fmtRunDay, groupScheduled } from "./scheduledItems";

afterEach(cleanup);

const t = createTranslator({ landing }, "landing");

describe("ScheduledPanelBody", () => {
  it("shows loading before the first read and an error with a retry when the read failed", () => {
    const { container, unmount } = render(
      <ScheduledPanelBody summary={null} loaded={false} now={MOCK_NOW} countsLine="" />,
    );
    expect(container.querySelector('[data-state="loading"]')?.textContent).toBe("Loading scheduled items…");
    unmount();
    const onRetry = vi.fn();
    render(<ScheduledPanelBody summary={null} loaded now={MOCK_NOW} countsLine="" onRetry={onRetry} />);
    expect(screen.getByRole("alert").textContent).toContain("Couldn't load scheduled items");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(onRetry).toHaveBeenCalledOnce();
  });

  it("tags a job whose last run failed", () => {
    const item: ScheduledItem = {
      kind: "job",
      id: "j1",
      name: "Daily sales report (SG)",
      schedule: "every day at 09:05",
      next_run_at: MOCK_NOW / 1000 + 600,
      profile: "default",
      owner_user_id: null,
      owner_name: null,
      project_id: null,
      last_run_at: null,
      last_status: "error",
    };
    const summary = { total: 1, projects: 0, cards: 0, cron_jobs: 1, next_run_at: item.next_run_at, items: [item] };
    render(<ScheduledPanelBody summary={summary} now={MOCK_NOW} countsLine="" />);
    const row = document.querySelector('[data-component="ScheduledRow"]')!;
    expect(row.querySelector('[data-component="Pill"]')?.textContent).toBe("error");
  });

  it("groups paused schedules after active ones, newest-paused first, with date and reason", () => {
    const active: ScheduledItem = {
      kind: "project",
      id: "p1",
      name: "Daily digest",
      schedule: "every day at 08:00",
      next_run_at: MOCK_NOW / 1000 + 1800,
      profile: "default",
      owner_user_id: null,
      owner_name: null,
      project_id: "p1",
      last_run_at: null,
      last_status: null,
      state: "active",
    };
    const pausedOlder: ScheduledItem = {
      ...active,
      id: "p2",
      project_id: "p2",
      name: "Email & Calendar sync",
      next_run_at: null,
      state: "paused",
      paused_at: new Date(2026, 11, 9, 10, 0).getTime() / 1000,
      paused_reason: "Paused pending your test run",
    };
    const pausedNewer: ScheduledItem = {
      ...active,
      kind: "job",
      id: "j2",
      project_id: null,
      name: "Weekly invoice check",
      next_run_at: null,
      state: "paused",
      paused_at: new Date(2026, 11, 12, 14, 0).getTime() / 1000,
      paused_reason: "Waiting for Q4 numbers",
    };
    const summary = {
      total: 1,
      projects: 1,
      cards: 0,
      cron_jobs: 0,
      paused: 2,
      next_run_at: active.next_run_at,
      items: [active, pausedOlder, pausedNewer],
    };
    expect(groupScheduled(summary.items).map((g) => g.kind)).toEqual(["project", "paused"]);
    expect(groupScheduled(summary.items)[1].items.map((i) => i.id)).toEqual(["j2", "p2"]);

    render(<ScheduledPanelBody summary={summary} now={MOCK_NOW} countsLine="" />);
    const groups = [...document.querySelectorAll("[data-group]")];
    expect(groups.map((g) => g.getAttribute("data-group"))).toEqual(["project", "paused"]);
    const pausedRows = [...groups[1].querySelectorAll('[data-component="ScheduledRow"]')];
    expect(pausedRows.map((r) => r.getAttribute("data-state"))).toEqual(["paused", "paused"]);
    expect(pausedRows[0].textContent).toContain("Weekly invoice check");
    expect(pausedRows[0].textContent).toContain("Waiting for Q4 numbers");
    expect(pausedRows[0].querySelector('[data-testid="scheduled-paused-reason"]')?.textContent).toContain("Waiting for Q4 numbers");
    expect(pausedRows[1].textContent).toContain("Email & Calendar sync");
    expect(pausedRows[1].textContent).toContain(fmtPausedSince(pausedOlder.paused_at, t));
  });

  it("formats tooltip as 'N scheduled · M paused · Next: <name> in <time>' when active and paused both exist", () => {
    const mixed = {
      total: 9,
      projects: 2,
      cards: 1,
      cron_jobs: 6,
      paused: 1,
      next_run_at: MOCK_NOW / 1000 + 3 * 60,
      items: [
        {
          kind: "job" as const,
          id: "j1",
          name: "Inbox triage",
          schedule: "every 15m",
          next_run_at: MOCK_NOW / 1000 + 3 * 60,
          profile: "default",
          owner_user_id: null,
          owner_name: "Leo",
          project_id: null,
          last_run_at: null,
          last_status: "ok" as const,
        },
      ],
    };
    expect(scheduledTooltip(mixed, MOCK_NOW, t)).toBe("9 scheduled · 1 paused · Next: Inbox triage in 3m");
  });

  it("renders ScheduledButton and tooltip when only paused schedules exist", () => {
    const pausedOnly = {
      total: 0,
      projects: 0,
      cards: 0,
      cron_jobs: 0,
      paused: 2,
      next_run_at: null,
      items: [
        {
          kind: "project" as const,
          id: "p54",
          name: "Inbox to Calendar",
          schedule: "every 1 hr 08:00–19:00",
          next_run_at: null,
          profile: "default",
          owner_user_id: null,
          owner_name: null,
          project_id: "p54",
          last_run_at: null,
          last_status: null,
          state: "paused" as const,
          paused_at: new Date(2026, 11, 9, 10, 0).getTime() / 1000,
          paused_reason: "Waiting for test run",
        },
      ],
    };
    expect(scheduledTooltip(pausedOnly, MOCK_NOW, t)).toBe("2 paused");
    render(<ScheduledButton summary={pausedOnly} now={MOCK_NOW} />);
    const btn = screen.getByRole("button", { name: /Scheduled: 0 active, 2 paused/ });
    expect(btn.getAttribute("data-paused")).toBe("2");
    expect(screen.getByTestId("scheduled-paused-badge").textContent).toBe("2 paused");
    fireEvent.click(btn);
    expect(screen.getByRole("dialog")).toBeTruthy();
    expect(screen.getByTestId("scheduled-paused-reason").textContent).toContain("Waiting for test run");
    expect(screen.getByRole("button", { name: "Resume" })).toBeTruthy();
  });
});

describe("scheduled time labels", () => {
  const now = new Date(2026, 11, 13, 8, 48).getTime();
  const at = (d: number, h: number, m: number) => new Date(2026, 11, 13 + d, h, m).getTime() / 1000;

  it("says in 4m · 08:52 today, tomorrow · 09:30, and in 3d · weekday later", () => {
    expect(fmtNextRun(at(0, 8, 52), now, t)).toBe("in 4m · 08:52");
    expect(fmtNextRun(at(0, 8, 52), now, t, true)).toBe("in 4m");
    expect(fmtNextRun(at(1, 9, 30), now, t)).toBe("tomorrow · 09:30");
    expect(fmtNextRun(at(1, 9, 30), now, t, true)).toBe("tomorrow");
    const sunday = new Date(at(3, 2, 0) * 1000).toLocaleDateString(undefined, { weekday: "short" });
    expect(fmtNextRun(at(3, 2, 0), now, t)).toBe(`in 3d · ${sunday} 02:00`);
    expect(fmtNextRun(at(3, 2, 0), now, t, true)).toBe("in 3d");
    expect(fmtNextRun(at(0, 8, 0), now, t)).toBe("due · 08:00");
    expect(fmtNextRun(null, now, t)).toBe("no next run");
  });

  it("says 11m ago today, yesterday, then days ago", () => {
    expect(fmtAgo(at(0, 8, 37), now, t)).toBe("11m ago");
    expect(fmtAgo(at(-1, 23, 0), now, t)).toBe("yesterday");
    expect(fmtAgo(at(-4, 9, 0), now, t)).toBe("4d ago");
  });

  it("names a run's day: Today, Yesterday, then the date", () => {
    expect(fmtRunDay(at(0, 8, 5), now, t)).toBe("Today · 08:05");
    expect(fmtRunDay(at(-1, 9, 5), now, t)).toBe("Yesterday · 09:05");
    const day = new Date(at(-2, 9, 5) * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short" });
    expect(fmtRunDay(at(-2, 9, 5), now, t)).toBe(`${day} · 09:05`);
  });
});
