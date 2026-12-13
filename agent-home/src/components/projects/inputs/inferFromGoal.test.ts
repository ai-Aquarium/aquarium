import { describe, expect, it } from "vitest";

import {
  GOAL_MAX_CHARS,
  NAME_MAX_CHARS,
  cadenceForPreset,
  cronScheduleForPreset,
  goalSentenceFromText,
  inferCadenceFromGoal,
  inferNameFromGoal,
  inferOutputFromGoal,
} from "@/components/projects/inputs/inferFromGoal";

const MOCKUP_GOAL =
  "Every Monday, check the prices of our 5 main competitors' flagship products and email a one-page comparison to the sales team.";

describe("inferCadenceFromGoal", () => {
  it("parses the mockup's 'Every Monday' goal into weekly_mon at 9:00", () => {
    expect(inferCadenceFromGoal(MOCKUP_GOAL)).toEqual({
      preset: "weekly_mon",
      cadence: "repeatable",
      time: "9:00",
      inferred: true,
    });
  });

  it("parses specific weekdays and explicit times", () => {
    expect(inferCadenceFromGoal("Every Friday at 4:30pm, email the weekly wrap")).toEqual({
      preset: "weekly_fri",
      cadence: "repeatable",
      time: "16:30",
      inferred: true,
    });
    expect(inferCadenceFromGoal("On Tuesdays at 8am, review open invoices")).toEqual({
      preset: "weekly_tue",
      cadence: "repeatable",
      time: "8:00",
      inferred: true,
    });
    expect(inferCadenceFromGoal("Each Wednesday at 14:00 check inventory")).toEqual({
      preset: "weekly_wed",
      cadence: "repeatable",
      time: "14:00",
      inferred: true,
    });
  });

  it("parses weekdays, daily, generic weekly, monthly, and standing duties", () => {
    expect(inferCadenceFromGoal("Every weekday morning, triage incoming tickets")).toMatchObject({
      preset: "weekdays",
      cadence: "repeatable",
      time: "9:00",
      inferred: true,
    });
    expect(inferCadenceFromGoal("Daily at 7:30am, send overnight alert digest")).toMatchObject({
      preset: "daily",
      cadence: "repeatable",
      time: "7:30",
      inferred: true,
    });
    expect(inferCadenceFromGoal("Every evening, summarise support queue")).toMatchObject({
      preset: "daily",
      cadence: "repeatable",
      time: "18:00",
      inferred: true,
    });
    expect(inferCadenceFromGoal("Compile a weekly sales roundup")).toMatchObject({
      preset: "weekly_mon",
      cadence: "repeatable",
      inferred: true,
    });
    expect(inferCadenceFromGoal("First of every month, reconcile vendor bills")).toMatchObject({
      preset: "monthly",
      cadence: "repeatable",
      inferred: true,
    });
    expect(
      inferCadenceFromGoal("Monitor the shared inbox continuously and flag urgent requests"),
    ).toMatchObject({
      preset: "standing",
      cadence: "standing",
      inferred: true,
    });
  });

  it("defaults to one_off with inferred=false when no schedule is mentioned", () => {
    expect(inferCadenceFromGoal("Draft a partnership MOU with ConnectAR Ltd.")).toEqual({
      preset: "one_off",
      cadence: "one_off",
      time: "9:00",
      inferred: false,
    });
    expect(inferCadenceFromGoal("")).toEqual({
      preset: "one_off",
      cadence: "one_off",
      time: "9:00",
      inferred: false,
    });
  });

  it("keeps singular 'on <weekday>' as one_off while plural 'on <weekdays>' is weekly", () => {
    expect(inferCadenceFromGoal("On Friday, prepare the handover")).toEqual({
      preset: "one_off",
      cadence: "one_off",
      time: "9:00",
      inferred: false,
    });
    expect(inferCadenceFromGoal("On Fridays, send the team digest")).toMatchObject({
      preset: "weekly_fri",
      cadence: "repeatable",
      inferred: true,
    });
  });

  it("maps every preset back to a valid ProjectCadence", () => {
    expect(cadenceForPreset("one_off")).toBe("one_off");
    expect(cadenceForPreset("weekly_mon")).toBe("repeatable");
    expect(cadenceForPreset("monthly")).toBe("repeatable");
    expect(cadenceForPreset("standing")).toBe("standing");
  });

  it("converts repeatable presets and times into 5-field cron schedules", () => {
    expect(cronScheduleForPreset("weekly_mon", "9:00")).toBe("0 9 * * 1");
    expect(cronScheduleForPreset("weekly_fri", "16:30")).toBe("30 16 * * 5");
    expect(cronScheduleForPreset("daily", "8:15")).toBe("15 8 * * *");
    expect(cronScheduleForPreset("weekdays", "9:00")).toBe("0 9 * * 1-5");
    expect(cronScheduleForPreset("monthly", "9:00")).toBe("0 9 1 * *");
    expect(cronScheduleForPreset("one_off", "9:00")).toBeNull();
    expect(cronScheduleForPreset("standing", "9:00")).toBeNull();
  });
});

describe("inferNameFromGoal", () => {
  it("strips leading cadence phrases and respects NAME_MAX_CHARS", () => {
    const name = inferNameFromGoal(MOCKUP_GOAL);
    expect(name).not.toMatch(/^every monday/i);
    expect(name.length).toBeGreaterThan(10);
    expect(name.length).toBeLessThanOrEqual(NAME_MAX_CHARS);
    expect(name[0]).toBe(name[0].toUpperCase());
  });

  it("handles plain one-off goals cleanly", () => {
    expect(inferNameFromGoal("Draft a partnership MOU with ConnectAR Ltd.")).toBe(
      "Draft a partnership MOU with ConnectAR Ltd",
    );
    expect(inferNameFromGoal("   ")).toBe("");
  });
});

describe("inferOutputFromGoal", () => {
  it("extracts the deliverable phrase after an action verb", () => {
    expect(inferOutputFromGoal(MOCKUP_GOAL)).toBe("One-page comparison to the sales team");
    expect(inferOutputFromGoal("Draft a partnership MOU with ConnectAR Ltd.")).toBe(
      "Partnership MOU with ConnectAR Ltd",
    );
  });

  it("does not strip leading letters from words starting with an article prefix", () => {
    expect(inferOutputFromGoal("Prepare annual accounts")).toBe("Annual accounts");
    expect(inferOutputFromGoal("Draft thematic summary")).toBe("Thematic summary");
  });

  it("falls back to the inferred name when no deliverable verb appears", () => {
    expect(inferOutputFromGoal("Every Monday, competitor price audit")).toBe(
      "Competitor price audit",
    );
  });
});

describe("goalSentenceFromText", () => {
  it("keeps short goals intact and truncates long briefs to GOAL_MAX_CHARS", () => {
    expect(goalSentenceFromText(MOCKUP_GOAL)).toBe(MOCKUP_GOAL);
    const long =
      "Check all vendor pricing across five regional spreadsheets. " +
      "Then verify currency conversions, compare against last quarter's baseline, " +
      "and attach an executive summary with recommended contract renegotiations.";
    const goal = goalSentenceFromText(long);
    expect(goal.length).toBeLessThanOrEqual(GOAL_MAX_CHARS);
    expect(goal).toBe("Check all vendor pricing across five regional spreadsheets.");
  });

  it("never splits a multi-code-unit emoji when truncating", () => {
    const emojis = "🚀".repeat(80);
    const name = inferNameFromGoal(emojis);
    expect(Array.from(name).length).toBeLessThanOrEqual(NAME_MAX_CHARS);
    expect(/[\uD800-\uDFFF]/.test(name.replace(/[\uD800-\uDBFF][\uDC00-\uDFFF]/g, ""))).toBe(false);

    const longGoal = "🔥".repeat(200);
    const goal = goalSentenceFromText(longGoal);
    expect(Array.from(goal).length).toBeLessThanOrEqual(GOAL_MAX_CHARS);
    expect(/[\uD800-\uDFFF]/.test(goal.replace(/[\uD800-\uDBFF][\uDC00-\uDFFF]/g, ""))).toBe(false);
  });
});
