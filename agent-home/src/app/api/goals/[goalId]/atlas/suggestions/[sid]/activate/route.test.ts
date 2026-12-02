import { beforeEach, describe, expect, it, vi } from "vitest";

import { POST } from "@/app/api/goals/[goalId]/atlas/suggestions/[sid]/activate/route";
import { HermesApiError } from "@/lib/api/client";
import type { Principal } from "@/types";

const getPrincipal = vi.fn<() => Promise<Principal | null>>();
const activateGoalSuggestion = vi.fn<
  (goalId: string, sid: string, input?: unknown) => Promise<unknown>
>();

vi.mock("@/lib/auth/principal", () => ({
  getPrincipal: () => getPrincipal(),
  apiClientForRequest: async () => ({ activateGoalSuggestion }),
}));

function post(goalId: string, sid: string, body?: unknown): Promise<Response> {
  return POST(
    new Request(
      `http://home.test/api/goals/${goalId}/atlas/suggestions/${sid}/activate`,
      {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: body === undefined ? "" : JSON.stringify(body),
      },
    ),
    { params: Promise.resolve({ goalId, sid }) },
  ) as unknown as Promise<Response>;
}

describe("POST /api/goals/[goalId]/atlas/suggestions/[sid]/activate", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getPrincipal.mockResolvedValue({
      user_id: "ada",
      display: "Ada",
      role: "member",
      channels: [],
      is_owner: false,
    });
  });

  it("is 401 without a principal and never calls upstream", async () => {
    getPrincipal.mockResolvedValue(null);
    const res = await post("g-1", "S3");
    expect(res.status).toBe(401);
    expect(activateGoalSuggestion).not.toHaveBeenCalled();
  });

  it("forwards the goal id, sid and body overrides upstream", async () => {
    activateGoalSuggestion.mockResolvedValue({ sid: "S3", status: "active" });
    const res = await post("g-1", "S3", { name: "unit cost" });
    expect(res.status).toBe(200);
    expect(activateGoalSuggestion).toHaveBeenCalledWith("g-1", "S3", {
      name: "unit cost",
    });
    expect(await res.json()).toEqual({ sid: "S3", status: "active" });
  });

  it("an empty body activates with no overrides", async () => {
    activateGoalSuggestion.mockResolvedValue({ status: "active" });
    await post("g-1", "S3");
    expect(activateGoalSuggestion).toHaveBeenCalledWith("g-1", "S3", {});
  });

  it("passes the upstream 409 for a wrong-state row through", async () => {
    activateGoalSuggestion.mockRejectedValue(
      new HermesApiError(409, "suggestion S3 is declined"),
    );
    const res = await post("g-1", "S3");
    expect(res.status).toBe(409);
    expect(await res.json()).toEqual({
      error: "api_error",
      detail: "suggestion S3 is declined",
    });
  });

  it("maps an unreachable AI layer to 502", async () => {
    activateGoalSuggestion.mockRejectedValue(new Error("fetch failed"));
    const res = await post("g-1", "S3");
    expect(res.status).toBe(502);
    expect((await res.json()).error).toBe("api_unreachable");
  });
});
