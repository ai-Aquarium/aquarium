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
const { jobRunsUrl } = await import("./JobRunsSheet");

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
    const rows = [...section.querySelectorAll('[data-component="ScheduledRow"]')];
    expect(rows.map((r) => r.getAttribute("data-id"))).toEqual(["soon", "later"]);
    expect(rows[1].textContent).toContain("every day at 09:00");
    expect(rows[1].textContent).toContain("last run 10m ago");
    expect(rows[1].textContent).toContain("last run failed");
    expect(rows[0].textContent).toContain("last run ok");
  });

  it("offers last runs only to owners and admins", () => {
    const { unmount } = render(<ScheduledJobsSection />);
    expect(screen.queryByRole("button", { name: /Show the last runs/ })).toBeNull();
    unmount();
    render(<ScheduledJobsSection canSeeRuns />);
    expect(screen.getAllByRole("button", { name: /Show the last runs/ })).toHaveLength(2);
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

  it("opens a job's last runs with time, result and duration from the job's profile", async () => {
    const start = NOW / 1000 - 3600;
    const fetchMock = vi.fn(async () =>
      new Response(
        JSON.stringify({
          runs: [
            { id: "s1", started_at: start, ended_at: start + 90, end_reason: "cron_complete" },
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
    fireEvent.click(screen.getByRole("button", { name: "Show the last runs of Weekly report" }));
    expect(fetchMock).toHaveBeenCalledWith("/api/cron/jobs/later/runs?limit=20&agent=writer", expect.anything());
    const sheet = await waitFor(() => {
      const el = document.querySelector('[data-component="JobRunsSheet"]');
      if (!el?.querySelector('[data-state="list"]')) throw new Error("not loaded");
      return el as HTMLElement;
    });
    const rows = [...sheet.querySelectorAll("tbody tr")];
    expect(rows).toHaveLength(3);
    expect(rows[0].textContent).toContain("finished");
    expect(rows[0].textContent).toContain("1m 30s");
    expect(rows[1].textContent).toContain("stopped (error)");
    expect(rows[2].textContent).toContain("didn't finish");
    expect(rows[2].textContent).toContain("—");
  });

  it("shows the error with a retry when the runs read fails", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ detail: "forbidden" }), { status: 403 })),
    );
    render(<ScheduledJobsSection canSeeRuns />);
    fireEvent.click(screen.getByRole("button", { name: "Show the last runs of Inbox sweep" }));
    await waitFor(() => expect(screen.getByText("Couldn't load the runs (forbidden).")).toBeTruthy());
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
  });

  it("builds the runs URL without an agent when the job has no profile", () => {
    expect(jobRunsUrl({ id: "a b", profile: null })).toBe("/api/cron/jobs/a%20b/runs?limit=20");
  });
});
