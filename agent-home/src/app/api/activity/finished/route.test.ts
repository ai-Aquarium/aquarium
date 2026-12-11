/**
 * BFF route tests for /api/activity/finished (+ seen, dismiss, clear).
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

import { GET } from "@/app/api/activity/finished/route";
import { POST as POST_CLEAR } from "@/app/api/activity/finished/clear/route";
import { POST as POST_DISMISS } from "@/app/api/activity/finished/dismiss/route";
import { POST as POST_SEEN } from "@/app/api/activity/finished/seen/route";
import { HermesApiError } from "@/lib/api/client";
import type { ActivityFinished, FinishedItem, Principal } from "@/types";

const getPrincipal = vi.fn<() => Promise<Principal | null>>();
const activityFinished = vi.fn<() => Promise<ActivityFinished>>();
const markFinishedSeen = vi.fn();
const dismissFinished = vi.fn();
const clearFinished = vi.fn();

vi.mock("@/lib/auth/principal", () => ({
  getPrincipal: () => getPrincipal(),
  apiClientForRequest: async () => ({
    activityFinished,
    markFinishedSeen,
    dismissFinished,
    clearFinished,
    forwardIdempotencyKey: vi.fn(),
  }),
}));

vi.mock("next/headers", () => ({
  headers: async () => new Headers(),
}));

const ITEM: FinishedItem = {
  kind: "chat",
  id: "s1",
  name: "Draft reply",
  finished_at: 1700000000,
  href: "/chat?session=s1",
  profile: null,
  outcome: "done",
};

const OWNER: Principal = {
  user_id: "leo",
  display: "Leo",
  role: "owner",
  channels: [],
  is_owner: true,
};

describe("/api/activity/finished", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getPrincipal.mockResolvedValue(OWNER);
    activityFinished.mockResolvedValue({ items: [ITEM] });
    markFinishedSeen.mockResolvedValue({ ok: true, removed: true });
    dismissFinished.mockResolvedValue({ ok: true, removed: true });
    clearFinished.mockResolvedValue({ ok: true, removed: 1 });
  });

  it("GET returns 401 when unauthenticated", async () => {
    getPrincipal.mockResolvedValue(null);
    const res = await GET();
    expect(res.status).toBe(401);
    expect(activityFinished).not.toHaveBeenCalled();
  });

  it("GET relays finished items", async () => {
    const res = await GET();
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ items: [ITEM] });
  });

  it("GET surfaces upstream 401 as 401 and other failures as 502", async () => {
    activityFinished.mockRejectedValue(new HermesApiError(401, "Unauthorized"));
    expect((await GET()).status).toBe(401);

    activityFinished.mockRejectedValue(new Error("down"));
    expect((await GET()).status).toBe(502);
  });

  it("POST /seen validates kind & id and forwards to upstream", async () => {
    const bad = await POST_SEEN(
      new Request("http://localhost/api/activity/finished/seen", {
        method: "POST",
        body: JSON.stringify({ kind: "bad", id: "s1" }),
      }),
    );
    expect(bad.status).toBe(400);

    const ok = await POST_SEEN(
      new Request("http://localhost/api/activity/finished/seen", {
        method: "POST",
        body: JSON.stringify({ kind: "chat", id: "s1" }),
      }),
    );
    expect(ok.status).toBe(200);
    expect(markFinishedSeen).toHaveBeenCalledWith("chat", "s1");
  });

  it("POST /dismiss validates kind & id and forwards to upstream", async () => {
    const bad = await POST_DISMISS(
      new Request("http://localhost/api/activity/finished/dismiss", {
        method: "POST",
        body: JSON.stringify({ kind: "project_run", id: "" }),
      }),
    );
    expect(bad.status).toBe(400);

    const ok = await POST_DISMISS(
      new Request("http://localhost/api/activity/finished/dismiss", {
        method: "POST",
        body: JSON.stringify({ kind: "project_run", id: "r1" }),
      }),
    );
    expect(ok.status).toBe(200);
    expect(dismissFinished).toHaveBeenCalledWith("project_run", "r1");
  });

  it("POST /clear forwards to upstream", async () => {
    const res = await POST_CLEAR();
    expect(res.status).toBe(200);
    expect(clearFinished).toHaveBeenCalledOnce();
  });
});
