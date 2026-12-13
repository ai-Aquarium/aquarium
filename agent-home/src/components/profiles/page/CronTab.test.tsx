// @vitest-environment jsdom
import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { CronTab } from "./HistoryTabs";

afterEach(cleanup);

describe("CronTab", () => {
  it("shows the next run from the API's ISO next_run_at and the schedule", () => {
    const next = new Date(Date.now() + 2 * 3600_000 + 30_000).toISOString();
    const { container } = render(
      <CronTab
        jobs={[
          { id: "j1", name: "Morning brief", enabled: true, next_run_at: next, schedule_display: "every day at 09:00" },
          { id: "j2", name: "Paused", enabled: false, next_run_at: null },
        ]}
      />,
    );
    const first = container.querySelector('[data-job="j1"]')!;
    expect(first.querySelector('[data-field="next-run"]')?.textContent).toMatch(/^next run in 2h 00m · /);
    expect(first.querySelector('[data-field="schedule"]')?.textContent).toBe("every day at 09:00");
    const second = container.querySelector('[data-job="j2"]')!;
    expect(second.querySelector('[data-field="next-run"]')).toBeNull();
    expect(second.textContent).toContain("off");
  });

  it("still reads a numeric next_run_at", () => {
    const { container } = render(
      <CronTab jobs={[{ id: "j", name: "n", next_run_at: Math.floor(Date.now() / 1000) + 90 }]} />,
    );
    expect(container.querySelector('[data-field="next-run"]')?.textContent).toMatch(/^next run in 1m/);
  });
});
