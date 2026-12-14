import { describe, expect, it } from "vitest";

import { playbook, project } from "@/components/projects/dashboard/__fixtures__/dashboard";
import { extraFindings, isRunnable, readinessItems } from "@/components/projects/readiness";
import type { ProjectDoctorDetail } from "@/types";

describe("readinessItems", () => {
  it("lets a repeatable project with no schedule start by hand", () => {
    const items = readinessItems(project({ cadence: "repeatable", schedule: null }), playbook());
    expect(isRunnable(items)).toBe(true);
  });
});

describe("schedule health findings", () => {
  it("maps schedule_paused and detached_schedule findings to actionable Settings links", () => {
    const doctor: ProjectDoctorDetail = {
      slug: "p54",
      health: "attention",
      clean: false,
      findings: [
        { code: "schedule_paused", severity: "attention", detail: "Schedule paused for 5 days." },
        { code: "detached_schedule", severity: "attention" },
      ],
    };
    const findings = extraFindings(doctor, []);
    expect(findings.map((f) => f.code)).toEqual(["schedule_paused", "detached_schedule"]);
    expect(findings[0]).toMatchObject({
      text: "Schedule paused for 5 days.",
      anchor: "?tab=settings",
      tab: "settings",
      actionLabel: "Open schedule settings",
    });
    expect(findings[1].text).toContain("separate cron job");
    expect(findings[1]).toMatchObject({
      anchor: "?tab=settings",
      tab: "settings",
      actionLabel: "Review schedule settings",
    });
  });
});
