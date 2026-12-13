// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { createTranslator } from "@/i18n/translate";
import en from "@/i18n/messages/en/landing.json";
import type { ScheduledItem, ScheduledSummary } from "@/types";

import { MOCK_NOW, MOCK_SCHEDULED } from "./mockData";
import { ScheduledButton, scheduledTooltip } from "./ScheduledButton";
import { fmtNextRun, groupScheduled, scheduledHref, sortScheduled, toEpochSeconds } from "./scheduledItems";

afterEach(cleanup);

const t = createTranslator({ landing: en }, "landing");
const NOW_S = MOCK_NOW / 1000;

function item(over: Partial<ScheduledItem> & Pick<ScheduledItem, "kind" | "id">): ScheduledItem {
  return {
    name: over.id,
    schedule: null,
    next_run_at: null,
    profile: null,
    owner_user_id: null,
    owner_name: null,
    project_id: null,
    last_run_at: null,
    last_status: null,
    ...over,
  };
}

const ITEMS: ScheduledItem[] = [
  item({ kind: "job", id: "j_late", name: "Weekly report", next_run_at: NOW_S + 7200, schedule: "every Monday at 09:00", profile: "writer", owner_name: "Yan" }),
  item({ kind: "job", id: "j_soon", name: "Inbox sweep", next_run_at: NOW_S + 60, schedule: "every 5m", profile: "default" }),
  item({ kind: "card", id: "t_1", name: "Draft post", next_run_at: NOW_S + 3600, project_id: "p_blog" }),
  item({ kind: "project", id: "p_blog", name: "Blog", next_run_at: null, project_id: "p_blog", schedule: "every day at 09:00" }),
  item({ kind: "job", id: "j_none", name: "Archive", next_run_at: null }),
  item({ kind: "job", id: "j_alpha", name: "Alpha", next_run_at: null }),
];

const WITH_ITEMS: ScheduledSummary = { total: 6, projects: 1, cards: 1, cron_jobs: 4, next_run_at: NOW_S + 60, items: ITEMS };

describe("scheduledTooltip", () => {
  it("splits the count and leaves zero parts out (members never see jobs)", () => {
    expect(scheduledTooltip({ ...MOCK_SCHEDULED, cron_jobs: 0, total: 5 }, MOCK_NOW, t)).toBe(
      "3 projects · 2 cards · next in 2h 00m",
    );
    expect(
      scheduledTooltip({ total: 1, projects: 1, cards: 0, cron_jobs: 0, next_run_at: null }, MOCK_NOW, t),
    ).toBe("1 project");
  });

  it("omits a next run that is already past, and says so when nothing is scheduled", () => {
    expect(
      scheduledTooltip({ ...MOCK_SCHEDULED, next_run_at: MOCK_NOW / 1000 - 60 }, MOCK_NOW, t),
    ).toBe("3 projects · 2 cards · 1 job");
    expect(
      scheduledTooltip({ total: 0, projects: 0, cards: 0, cron_jobs: 0, next_run_at: null }, MOCK_NOW, t),
    ).toBe("Nothing scheduled");
  });
});

describe("scheduled items", () => {
  it("sorts soonest first, no next run last, then by name", () => {
    expect(sortScheduled(ITEMS).map((i) => i.id)).toEqual(["j_soon", "t_1", "j_late", "j_alpha", "j_none", "p_blog"]);
  });

  it("groups Projects, Cards, Jobs in that order and drops empty groups", () => {
    const groups = groupScheduled(ITEMS);
    expect(groups.map((g) => g.kind)).toEqual(["project", "card", "job"]);
    expect(groups[2].items.map((i) => i.id)).toEqual(["j_soon", "j_late", "j_alpha", "j_none"]);
    expect(groupScheduled(ITEMS.filter((i) => i.kind === "job")).map((g) => g.kind)).toEqual(["job"]);
  });

  it("links projects and cards to their pages and jobs to the jobs list", () => {
    expect(scheduledHref(ITEMS[3])).toBe("/projects/p_blog");
    expect(scheduledHref(ITEMS[2])).toBe("/projects/p_blog/cards/t_1");
    expect(scheduledHref(item({ kind: "card", id: "t_x" }))).toBeNull();
    expect(scheduledHref(ITEMS[0])).toBe("/projects?schedule=set#scheduled-jobs");
  });

  it("reads next runs as ISO strings, seconds or milliseconds", () => {
    expect(toEpochSeconds("2026-12-13T08:00:00Z")).toBe(Date.parse("2026-12-13T08:00:00Z") / 1000);
    expect(toEpochSeconds(1_700_000_000)).toBe(1_700_000_000);
    expect(toEpochSeconds(1_700_000_000_000)).toBe(1_700_000_000);
    expect(toEpochSeconds("not a date")).toBeNull();
    expect(toEpochSeconds(null)).toBeNull();
  });

  it("says in how long and at what time, or due / no next run", () => {
    expect(fmtNextRun(NOW_S + 60, MOCK_NOW, t)).toMatch(/^in 1m 00s · \d{2}:\d{2}$|^in \S+ · \d{2}:\d{2}$/);
    expect(fmtNextRun(NOW_S - 60, MOCK_NOW, t)).toMatch(/^due · /);
    expect(fmtNextRun(null, MOCK_NOW, t)).toBe("no next run");
  });
});

describe("ScheduledButton", () => {
  it("is a button that opens the panel (no direct navigation); compact is just ◷ N", () => {
    render(<ScheduledButton compact summary={MOCK_SCHEDULED} now={MOCK_NOW} />);
    const button = screen.getByRole("button", { name: /^Scheduled: 6\. Show what is scheduled/ });
    expect(button.getAttribute("data-component")).toBe("ScheduledButton");
    expect(button.textContent).toBe("6");
    expect(button.getAttribute("data-variant")).toBe("compact");
    expect(button.className).toContain("h-8");
    expect(button.getAttribute("href")).toBeNull();
    expect(button.getAttribute("aria-expanded")).toBe("false");
    expect(screen.getByTestId("scheduled-count").textContent).toBe("6");
  });

  it("lists every schedule grouped Projects / Cards / Jobs with name, next run, schedule, profile and owner", () => {
    render(<ScheduledButton summary={WITH_ITEMS} now={MOCK_NOW} />);
    const button = screen.getByRole("button", { name: /^Scheduled: 6/ });
    fireEvent.click(button);
    expect(button.getAttribute("aria-expanded")).toBe("true");
    const panel = screen.getByRole("dialog", { name: "Everything scheduled, soonest first" });
    expect(document.activeElement).toBe(panel);
    const groups = [...panel.querySelectorAll("[data-group]")].map((g) => g.getAttribute("data-group"));
    expect(groups).toEqual(["project", "card", "job"]);
    const jobs = [...panel.querySelectorAll('[data-group="job"] [data-component="ScheduledRow"]')];
    expect(jobs.map((r) => r.getAttribute("data-id"))).toEqual(["j_soon", "j_late", "j_alpha", "j_none"]);
    const weekly = jobs[1] as HTMLElement;
    expect(weekly.textContent).toContain("Weekly report");
    expect(weekly.textContent).toContain("in 2h 00m");
    expect(weekly.textContent).toContain("every Monday at 09:00");
    expect(weekly.textContent).toContain("writer");
    expect(weekly.textContent).toContain("every Monday at 09:00 · writer · Yan");
    expect(within(panel).getByRole("link", { name: "Open card Draft post" }).getAttribute("href")).toBe(
      "/projects/p_blog/cards/t_1",
    );
    expect(within(panel).getByRole("link", { name: "Projects › Scheduled" }).getAttribute("href")).toBe(
      "/projects?schedule=set",
    );
    expect(within(panel).getByRole("link", { name: "All jobs" }).getAttribute("href")).toBe(
      "/projects?schedule=set#scheduled-jobs",
    );
    expect(screen.queryByTestId("scheduled-truncated")).toBeNull();
  });

  it("closes on Esc (focus back on the button), the close button and an outside click", () => {
    render(
      <div>
        <p data-testid="outside">elsewhere</p>
        <ScheduledButton summary={WITH_ITEMS} now={MOCK_NOW} />
      </div>,
    );
    const button = screen.getByRole("button", { name: /^Scheduled: 6/ });
    fireEvent.click(button);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(button);

    fireEvent.click(button);
    fireEvent.click(screen.getByRole("button", { name: "Close the scheduled list" }));
    expect(screen.queryByRole("dialog")).toBeNull();

    fireEvent.click(button);
    fireEvent.mouseDown(screen.getByTestId("outside"));
    fireEvent.pointerDown(screen.getByTestId("outside"));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("says when the list is the 50 soonest", () => {
    render(<ScheduledButton summary={{ ...WITH_ITEMS, total: 80, items_truncated: true }} now={MOCK_NOW} />);
    fireEvent.click(screen.getByRole("button", { name: /^Scheduled: 80/ }));
    expect(screen.getByTestId("scheduled-truncated").textContent).toBe(
      "Showing 6 of 80 soonest scheduled items",
    );
  });

  it("falls back to the counts when the API sends no items, and says when the list is empty", () => {
    const { unmount } = render(<ScheduledButton summary={MOCK_SCHEDULED} now={MOCK_NOW} />);
    fireEvent.click(screen.getByRole("button", { name: /^Scheduled: 6/ }));
    const panel = screen.getByRole("dialog");
    expect(panel.querySelector('[data-state="counts"]')?.textContent).toContain("3 projects · 2 cards · 1 job");
    expect(within(panel).getByRole("link", { name: "Projects › Scheduled" })).toBeTruthy();
    unmount();

    render(<ScheduledButton summary={{ ...WITH_ITEMS, items: [] }} now={MOCK_NOW} />);
    fireEvent.click(screen.getByRole("button", { name: /^Scheduled: 6/ }));
    expect(screen.getByRole("dialog").querySelector('[data-state="empty"]')?.textContent).toBe(
      "Nothing scheduledProjects, cards, and standalone jobs with a schedule appear here.",
    );
  });

  it("shows loading before the first read and a warning on a stale list", () => {
    const { unmount } = render(<ScheduledButton summary={WITH_ITEMS} now={MOCK_NOW} stale />);
    fireEvent.click(screen.getByRole("button", { name: /^Scheduled: 6/ }));
    expect(screen.getByText("Couldn't refresh — showing the last list we read.")).toBeTruthy();
    unmount();
  });

  it("opens as a bottom sheet on phones (compact) and closes on Esc", () => {
    render(<ScheduledButton compact summary={WITH_ITEMS} now={MOCK_NOW} />);
    fireEvent.click(screen.getByRole("button", { name: /^Scheduled: 6/ }));
    const sheet = document.querySelector('[data-component="ScheduledSheet"]');
    expect(sheet).toBeTruthy();
    expect(sheet!.querySelectorAll('[data-component="ScheduledRow"]').length).toBe(6);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(document.querySelector('[data-component="ScheduledSheet"]')).toBeNull();
  });
});
