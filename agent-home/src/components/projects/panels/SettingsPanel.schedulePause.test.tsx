// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ refresh: vi.fn(), push: vi.fn(), replace: vi.fn() }),
}));

import { project } from "@/components/projects/dashboard/__fixtures__/dashboard";
import { SettingsPanel } from "@/components/projects/panels/SettingsPanel";
import type { ProjectDetail } from "@/types";

function detail(over: Partial<ProjectDetail> = {}): ProjectDetail {
  return {
    ...project({
      slug: "p54",
      cadence: "repeatable",
      schedule: "0 8-19 * * *",
      cron_job_id: "c1",
      schedule_paused: false,
      schedule_paused_at: null,
      schedule_paused_reason: null,
    }),
    people: [],
    runs: [],
    outputs: [],
    members: [],
    ...over,
  } as ProjectDetail;
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("SettingsPanel schedule pause/resume", () => {
  it("validates pause reason (3-200 chars), supports Escape to cancel, pauses and resumes via BFF", async () => {
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/projects/p54/schedule/pause" && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        return new Response(
          JSON.stringify({
            schedule: "0 8-19 * * *",
            cron_job_id: "c1",
            next_run_at: null,
            paused: true,
            paused_at: 1796810400,
            paused_reason: body.reason,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url === "/api/projects/p54/schedule/resume" && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            schedule: "0 8-19 * * *",
            cron_job_id: "c1",
            next_run_at: 1796814000,
            paused: false,
            paused_at: null,
            paused_reason: null,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      return new Response("{}", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<SettingsPanel project={detail()} canLead hasActivePlan />);

    const pauseBtn = screen.getByRole("button", { name: "Pause schedule" });
    fireEvent.click(pauseBtn);
    const input = screen.getByRole("textbox", { name: /Reason for pausing/ });

    // Too-short reason shows validation alert without calling fetch.
    fireEvent.change(input, { target: { value: "no" } });
    fireEvent.submit(input.closest("form")!);
    expect(screen.getByRole("alert").textContent).toContain("Please enter a reason (3–200 characters) before pausing.");
    expect(fetchMock).not.toHaveBeenCalled();

    // Escape closes the dialog and restores focus to Pause schedule.
    fireEvent.keyDown(input.closest("form")!, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Pause schedule" }));

    // Valid reason pauses the schedule (and Shift+Tab stays trapped in the dialog).
    fireEvent.click(screen.getByRole("button", { name: "Pause schedule" }));
    const dialog = screen.getByRole("dialog");
    const closeBtn = screen.getByRole("button", { name: "Close pause dialog" });
    closeBtn.focus();
    fireEvent.keyDown(dialog, { key: "Tab", shiftKey: true });
    expect(dialog.contains(document.activeElement)).toBe(true);
    const reasonInput = screen.getByRole("textbox", { name: /Reason for pausing/ });
    fireEvent.change(reasonInput, { target: { value: "Waiting for test run to finish" } });
    fireEvent.submit(reasonInput.closest("form")!);

    await waitFor(() => expect(document.querySelector('[data-component="SchedulePausedBanner"]')).toBeTruthy());
    expect(screen.getByTestId("schedule-paused-reason").textContent).toContain("Waiting for test run to finish");
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/projects/p54/schedule/pause",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ reason: "Waiting for test run to finish" }),
      }),
    );

    // Resume restores active state.
    fireEvent.click(screen.getByRole("button", { name: "Resume schedule" }));
    await waitFor(() => expect(document.querySelector('[data-component="SchedulePausedBanner"]')).toBeNull());
    expect(screen.getByRole("button", { name: "Pause schedule" })).toBeTruthy();
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/projects/p54/schedule/resume",
      expect.objectContaining({ method: "POST", body: "{}" }),
    );
  });

  it("shows paused reason read-only without Pause/Resume buttons when canLead is false", () => {
    render(
      <SettingsPanel
        project={detail({
          schedule_paused: true,
          schedule_paused_at: 1796810400,
          schedule_paused_reason: "Maintenance window",
        })}
        canLead={false}
        hasActivePlan
      />,
    );
    expect(document.querySelector('[data-component="SchedulePausedBanner"]')).toBeTruthy();
    expect(screen.getByTestId("schedule-paused-reason").textContent).toContain("Maintenance window");
    expect(screen.queryByRole("button", { name: "Resume schedule" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Pause schedule" })).toBeNull();
  });

  it("hides Pause schedule on older backends that omit schedule_paused", () => {
    render(
      <SettingsPanel
        project={detail({
          schedule_paused: undefined,
        })}
        canLead
        hasActivePlan
      />,
    );
    expect(screen.queryByRole("button", { name: "Pause schedule" })).toBeNull();
  });

  it("hides Pause schedule when the cron job is detached (cron_job_id is null)", () => {
    render(
      <SettingsPanel
        project={detail({
          cron_job_id: null,
        })}
        canLead
        hasActivePlan
      />,
    );
    expect(screen.queryByRole("button", { name: "Pause schedule" })).toBeNull();
  });

  it("renders pause request errors and Retry inside the open dialog", async () => {
    const fetchMock = vi.fn(async () =>
      new Response(JSON.stringify({ detail: "Schedule cannot be paused right now" }), { status: 409 }),
    );
    vi.stubGlobal("fetch", fetchMock);

    render(<SettingsPanel project={detail()} canLead hasActivePlan />);
    fireEvent.click(screen.getByRole("button", { name: "Pause schedule" }));
    const dialog = screen.getByRole("dialog");
    const reasonInput = screen.getByRole("textbox", { name: /Reason for pausing/ });
    fireEvent.change(reasonInput, { target: { value: "Waiting for test run 1" } });
    fireEvent.submit(dialog);

    await waitFor(() => {
      expect(dialog.querySelector('[role="alert"]')?.textContent).toContain(
        "Schedule cannot be paused right now",
      );
    });
    expect(dialog.contains(screen.getByRole("button", { name: /Try again|Retry/i }))).toBe(true);

    // Editing the reason clears the stale error/Retry so submitting sends the updated reason.
    fireEvent.change(reasonInput, { target: { value: "Corrected pause reason" } });
    expect(dialog.querySelector('[role="alert"]')).toBeNull();
  });
});
