import { describe, expect, it } from "vitest";

import {
  defaultPriorityForUnit,
  formatDuration,
  predictPosition,
  unitHref,
  waitedMinutes,
} from "@/components/queue/queue-helpers";
import type { WorkQueueWaitingUnit } from "@/types";

function waitingUnit(overrides: Partial<WorkQueueWaitingUnit>): WorkQueueWaitingUnit {
  return {
    id: "q-1",
    kind: "chat",
    title: "Test unit",
    profile: "default",
    ref: { type: "chat", session_id: "s-1" },
    user: { id: "u-1", name: "Alice" },
    role: "member",
    watched: false,
    position: 1,
    priority: 3,
    effective_priority: 3,
    aged_levels: 0,
    priority_set_by: null,
    enqueued_at: "2026-04-17T10:00:00Z",
    waited_s: 30,
    ...overrides,
  };
}

describe("queue-helpers", () => {
  it("formats durations cleanly across seconds, minutes, and hours", () => {
    expect(formatDuration(0)).toBe("0s");
    expect(formatDuration(45)).toBe("45s");
    expect(formatDuration(60)).toBe("1m");
    expect(formatDuration(258)).toBe("4m 18s");
    expect(formatDuration(3600)).toBe("1h");
    expect(formatDuration(4320)).toBe("1h 12m");
  });

  it("computes waitedMinutes clamped to at least 1", () => {
    expect(waitedMinutes(10)).toBe(1);
    expect(waitedMinutes(310)).toBe(5);
  });

  it("builds deep links for chat and project card refs only", () => {
    expect(unitHref({ type: "chat", session_id: "s-42" }, "default")).toBe("/chat?session=s-42");
    expect(unitHref({ type: "chat", session_id: "s-42" }, "ops")).toBe(
      "/chat?session=s-42&profile=ops",
    );
    expect(unitHref({ type: "chat", session_id: "agent:main:telegram:dm:123" }, "default")).toBeNull();
    expect(unitHref({ type: "card", project_id: "proj-1", card_id: "c-9" }, "default")).toBe(
      "/projects/proj-1/cards/c-9",
    );
    expect(unitHref({ type: "cron", job_id: "j-1" }, "default")).toBe(
      "/projects?schedule=set&job=j-1",
    );
    expect(unitHref({ type: "cron", job_id: "j-1" }, "ops")).toBe(
      "/projects?schedule=set&job=j-1&profile=ops",
    );
    expect(unitHref({ type: "system", name: "nightly" }, "default")).toBeNull();
  });

  it("predicts new queue position using priority, watched chat, and enqueue order", () => {
    const waiting: WorkQueueWaitingUnit[] = [
      waitingUnit({
        id: "q-admin",
        position: 1,
        priority: 2,
        effective_priority: 2,
        watched: true,
        enqueued_at: "2026-04-17T10:01:00Z",
      }),
      waitingUnit({
        id: "q-member-chat",
        position: 2,
        priority: 3,
        effective_priority: 3,
        watched: true,
        enqueued_at: "2026-04-17T10:02:00Z",
      }),
      waitingUnit({
        id: "q-member-card",
        kind: "card",
        position: 3,
        priority: 3,
        effective_priority: 3,
        watched: false,
        enqueued_at: "2026-04-17T10:00:30Z",
      }),
      waitingUnit({
        id: "q-system",
        kind: "system",
        position: 4,
        priority: 5,
        effective_priority: 4,
        aged_levels: 1,
        enqueued_at: "2026-04-17T09:55:00Z",
      }),
    ];

    // Raising q-member-card to priority 1 moves it to #1.
    expect(predictPosition(waiting, "q-member-card", 1)).toBe(1);
    // Raising q-member-card to priority 2 puts it after watched q-admin (#2).
    expect(predictPosition(waiting, "q-member-card", 2)).toBe(2);
    // Dropping q-admin to priority 5 puts it last (#4).
    expect(predictPosition(waiting, "q-admin", 5)).toBe(4);
  });

  it("resolves default priority for role and system units", () => {
    const roles = { owner: 1, admin: 2, member: 3, viewer: 4 };
    expect(defaultPriorityForUnit({ role: "owner" }, roles, 5)).toBe(1);
    expect(defaultPriorityForUnit({ role: "member" }, roles, 5)).toBe(3);
    expect(defaultPriorityForUnit({ role: null }, roles, 5)).toBe(5);
  });
});
