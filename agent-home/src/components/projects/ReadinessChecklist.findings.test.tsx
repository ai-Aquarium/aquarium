// @vitest-environment jsdom
import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { extraFindings } from "@/components/projects/readiness";
import { ReadinessChecklist } from "@/components/projects/ReadinessChecklist";
import type { ProjectDoctorDetail } from "@/types";

afterEach(cleanup);

describe("ReadinessChecklist schedule findings", () => {
  it("renders schedule_paused and detached_schedule rows with actionable links to Settings", () => {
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
    const { container } = render(<ReadinessChecklist items={[]} findings={findings} />);
    const pausedRow = container.querySelector('[data-finding-code="schedule_paused"]');
    const detachedRow = container.querySelector('[data-finding-code="detached_schedule"]');
    expect(pausedRow?.textContent).toContain("Schedule paused for 5 days.");
    expect(pausedRow?.querySelector("a")?.getAttribute("href")).toBe("?tab=settings");
    expect(pausedRow?.querySelector("a")?.textContent).toBe("Open Settings →");
    expect(detachedRow?.querySelector("a")?.textContent).toBe("Attach to project →");
  });
});
