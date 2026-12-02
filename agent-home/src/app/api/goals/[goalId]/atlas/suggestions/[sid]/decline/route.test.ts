import { beforeEach, describe, expect, it, vi } from "vitest";

import { POST } from "@/app/api/goals/[goalId]/atlas/suggestions/[sid]/decline/route";
import { HermesApiError } from "@/lib/api/client";
import type { Principal } from "@/types";

const getPrincipal = vi.fn<() => Promise<Principal | null>>();
const declineGoalSuggestion = vi.fn<
  (goalId: string, sid: string) => Promise<unknown>
>();

vi.mock("@/lib/auth/principal", () => ({
  getPrincipal: () => getPrincipal(),
  apiClientForRequest: async () => ({ declineGoalSuggestion }),
}));

function post(goalId: string, sid: string): Promise<Response> {
  return POST(
    new Request(
      `http://home.test/api/goals/${goalId}/atlas/suggestions/${sid}/decline`,
      { method: "POST" },
    ),
    { params: Promise.resolve({ goalId, sid }) },
  ) as unknown as Promise<Response>;
}

describe("POST /api/goals/[goalId]/atlas/suggestions/[sid]/decline", () => {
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
    expect(declineGoalSuggestion).not.toHaveBeenCalled();
  });

  it("forwards the goal id and sid upstream", async () => {
    declineGoalSuggestion.mockResolvedValue({ sid: "S3", status: "declined" });
    const res = await post("g-1", "S3");
    expect(res.status).toBe(200);
    expect(declineGoalSuggestion).toHaveBeenCalledWith("g-1", "S3");
    expect(await res.json()).toEqual({ sid: "S3", status: "declined" });
  });

  it("passes the upstream 403 for a session-less human gate through", async () => {
    declineGoalSuggestion.mockRejectedValue(
      new HermesApiError(403, "declining a goal suggestion is a human act"),
    );
    const res = await post("g-1", "S3");
    expect(res.status).toBe(403);
    expect((await res.json()).detail).toContain("human act");
  });

  it("maps an unreachable AI layer to 502", async () => {
    declineGoalSuggestion.mockRejectedValue(new Error("fetch failed"));
    const res = await post("g-1", "S3");
    expect(res.status).toBe(502);
    expect((await res.json()).error).toBe("api_unreachable");
  });
});
