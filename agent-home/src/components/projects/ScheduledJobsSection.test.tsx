// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ActivityRunningState } from "@/components/ui/useActivityRunning";
import type { ScheduledItem, ScheduledSummary } from "@/types";

const NOW = Date.UTC(2026, 11, 13, 7, 0, 0);
const state: { current: ActivityRunningState } = {
  current: { items: [], scheduled: null, loaded: false, stale: false, now: NOW },
};

vi.mock("@/components/ui/useActivityRunning", async (orig) => ({
  ...(await orig<typeof import("@/components/ui/useActivityRunning")>()),
  useActivityRunning: () => state.current,
}));

const { ScheduledJobsSection } = await import("./ScheduledJobsSection");
const { jobRunsUrl } = await import("./JobRuns");

function job(id: string, over: Partial<ScheduledItem> = {}): ScheduledItem {
  return {
    kind: "job",
    id,
    name: id,
    schedule: "every day at 09:00",
    next_run_at: null,
    profile: "writer",
    owner_user_id: null,
    owner_name: null,
    project_id: null,
    last_run_at: null,
    last_status: null,
    ...over,
  };
}

const SUMMARY: ScheduledSummary = {
  total: 3,
  projects: 1,
  cards: 0,
  cron_jobs: 2,
  next_run_at: NOW / 1000 + 60,
  items: [
    job("later", { name: "Weekly report", next_run_at: NOW / 1000 + 3600, last_run_at: NOW / 1000 - 600, last_status: "error" }),
    { ...job("p_1", { name: "Blog" }), kind: "project", project_id: "p_1" },
    job("soon", { name: "Inbox sweep", next_run_at: NOW / 1000 + 60, last_status: "ok" }),
  ],
};

function setState(over: Partial<ActivityRunningState>) {
  state.current = { items: [], scheduled: null, loaded: true, stale: false, now: NOW, ...over };
}

beforeEach(() => setState({ scheduled: SUMMARY }));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("ScheduledJobsSection", () => {
  it("lists only standalone jobs, soonest first, under the scheduled-jobs anchor", () => {
    render(<ScheduledJobsSection />);
    const section = document.getElementById("scheduled-jobs")!;
    expect(section.getAttribute("data-component")).toBe("ScheduledJobsSection");
    expect(within(section).getByRole("heading", { name: /Jobs not in a project/ })).toBeTruthy();
    const rows = [...section.querySelectorAll('[data-component="ScheduledJobRow"]')];
    expect(rows.map((r) => r.getAttribute("data-id"))).toEqual(["soon", "later"]);
    expect(rows[1].textContent).toContain("every day at 09:00");
    expect(rows[1].textContent).toContain("writer");
    const last = rows[1].querySelector('[data-testid="job-last-run"]')!;
    expect(last.textContent).toBe("error10m ago");
    expect(rows[0].querySelector('[data-testid="job-last-run"]')?.textContent).toBe("ok");
  });

  it("offers runs only to owners and admins", () => {
    const { unmount } = render(<ScheduledJobsSection />);
    expect(screen.queryByRole("button", { name: /recent runs/ })).toBeNull();
    expect(screen.queryByRole("columnheader", { name: "Recent runs" })).toBeNull();
    unmount();
    render(<ScheduledJobsSection canSeeRuns />);
    expect(screen.getAllByRole("button", { name: /Show the recent runs/ })).toHaveLength(2);
  });

  it("shows loading, error, empty and counts-only states", () => {
    setState({ loaded: false, scheduled: null });
    const { container, rerender } = render(<ScheduledJobsSection />);
    expect(container.querySelector('[data-state="loading"]')).toBeTruthy();
    setState({ scheduled: null });
    rerender(<ScheduledJobsSection />);
    expect(container.querySelector('[data-state="error"]')).toBeTruthy();
    setState({ scheduled: { ...SUMMARY, items: SUMMARY.items!.filter((i) => i.kind !== "job") } });
    rerender(<ScheduledJobsSection />);
    expect(container.querySelector('[data-state="empty"]')?.textContent).toBe("No scheduled jobs outside projects.");
    setState({ scheduled: { ...SUMMARY, items: undefined } });
    rerender(<ScheduledJobsSection />);
    expect(container.querySelector('[data-state="counts"]')?.textContent).toBe(
      "2 scheduled jobs; this server doesn't list them yet.",
    );
  });

  it("opens a job's recent runs under its row: when, ok/error, how long and a note", async () => {
    const start = NOW / 1000 - 3600;
    const fetchMock = vi.fn(async () =>
      new Response(
        JSON.stringify({
          runs: [
            { id: "s1", started_at: start, ended_at: start + 90, end_reason: "cron_complete", title: "Sent summary to #sales-sg" },
            { id: "s2", started_at: start - 86400, ended_at: start - 86400 + 5, end_reason: "error" },
            { id: "s3", started_at: start - 2 * 86400, ended_at: null },
          ],
          limit: 20,
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);
    render(<ScheduledJobsSection canSeeRuns />);
    const toggle = screen.getByRole("button", { name: "Show the recent runs of Weekly report" });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(toggle);
    expect(fetchMock).toHaveBeenCalledWith("/api/cron/jobs/later/runs?limit=20&agent=writer", expect.anything());
    const hide = screen.getByRole("button", { name: "Hide the recent runs of Weekly report" });
    expect(hide.getAttribute("aria-expanded")).toBe("true");
    const panel = document.getElementById(hide.getAttribute("aria-controls")!)!;
    expect(panel.textContent).toContain("Recent runs");
    expect(panel.textContent).toContain("profile: writer · owner/admin only");
    const rows = await waitFor(() => {
      const els = [...panel.querySelectorAll('[data-component="JobRun"]')];
      if (!els.length) throw new Error("not loaded");
      return els;
    });
    expect(rows.map((r) => r.getAttribute("data-status"))).toEqual(["ok", "error", "error"]);
    expect(rows[0].textContent).toContain("1m 30s");
    expect(rows[0].querySelector('[data-testid="job-run-note"]')?.textContent).toBe("Sent summary to #sales-sg");
    expect(rows[1].querySelector('[data-testid="job-run-note"]')?.textContent).toBe("error");
    expect(rows[2].querySelector('[data-testid="job-run-note"]')?.textContent).toBe("didn't finish");
    expect(rows[2].textContent).toContain("—");
    fireEvent.click(hide);
    expect(document.querySelector('[data-component="JobRuns"]')).toBeNull();
  });

  it("shows the error with a retry when the runs read fails", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ detail: "forbidden" }), { status: 403 })),
    );
    render(<ScheduledJobsSection canSeeRuns />);
    fireEvent.click(screen.getByRole("button", { name: "Show the recent runs of Inbox sweep" }));
    await waitFor(() => expect(screen.getByText("Couldn't load the runs (forbidden).")).toBeTruthy());
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
  });

  it("builds the runs URL without an agent when the job has no profile", () => {
    expect(jobRunsUrl({ id: "a b", profile: null })).toBe("/api/cron/jobs/a%20b/runs?limit=20");
  });

  it("renders paused standalone jobs after active jobs with paused badge, date and reason", () => {
    const pausedAt = new Date(2026, 11, 9, 9, 0).getTime() / 1000;
    setState({
      scheduled: {
        ...SUMMARY,
        paused: 1,
        items: [
          ...SUMMARY.items!,
          job("paused-1", {
            name: "Paused inbox sweep",
            state: "paused",
            next_run_at: null,
            paused_at: pausedAt,
            paused_reason: "Paused pending test run",
          }),
        ],
      },
    });
    render(<ScheduledJobsSection />);
    const rows = [...document.querySelectorAll('[data-component="ScheduledJobRow"]')];
    expect(rows.map((r) => r.getAttribute("data-id"))).toEqual(["soon", "later", "paused-1"]);
    expect(rows[2].getAttribute("data-state")).toBe("paused");
    expect(rows[2].textContent).toContain("Paused");
    expect(rows[2].querySelector('[data-testid="job-paused-reason"]')?.textContent).toBe("Paused pending test run");
  });
});
