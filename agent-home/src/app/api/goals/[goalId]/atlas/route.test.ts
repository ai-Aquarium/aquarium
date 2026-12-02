import { beforeEach, describe, expect, it, vi } from "vitest";

import { GET } from "@/app/api/goals/[goalId]/atlas/route";
import { HermesApiError } from "@/lib/api/client";
import type { Principal } from "@/types";

const getPrincipal = vi.fn<() => Promise<Principal | null>>();
const getGoalAtlas = vi.fn<
  (goalId: string, opts?: { agent?: string }) => Promise<unknown>
>();

vi.mock("@/lib/auth/principal", () => ({
  getPrincipal: () => getPrincipal(),
  apiClientForRequest: async () => ({ getGoalAtlas }),
}));

function get(goalId: string, query = ""): Promise<Response> {
  return GET(new Request(`http://home.test/api/goals/${goalId}/atlas${query}`), {
    params: Promise.resolve({ goalId }),
  }) as unknown as Promise<Response>;
}

describe("GET /api/goals/[goalId]/atlas", () => {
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
    const res = await get("g-1");
    expect(res.status).toBe(401);
    expect(getGoalAtlas).not.toHaveBeenCalled();
  });

  it("forwards the goal id and the agent filter upstream", async () => {
    getGoalAtlas.mockResolvedValue({ goal: { id: "g-1" } });
    const res = await get("g-1", "?agent=growth");
    expect(res.status).toBe(200);
    expect(getGoalAtlas).toHaveBeenCalledWith("g-1", { agent: "growth" });
    expect(await res.json()).toEqual({ goal: { id: "g-1" } });
  });

  it("omits the agent option when the query param is absent", async () => {
    getGoalAtlas.mockResolvedValue({ goal: { id: "g-1" } });
    await get("g-1");
    expect(getGoalAtlas).toHaveBeenCalledWith("g-1", { agent: undefined });
  });

  it("passes the upstream 404 for a missing or invisible goal through", async () => {
    getGoalAtlas.mockRejectedValue(
      new HermesApiError(404, "Goal not found"),
    );
    const res = await get("g-missing");
    expect(res.status).toBe(404);
    expect(await res.json()).toEqual({
      error: "api_error",
      detail: "Goal not found",
    });
  });

  it("maps an unreachable AI layer to 502", async () => {
    getGoalAtlas.mockRejectedValue(new Error("fetch failed"));
    const res = await get("g-1");
    expect(res.status).toBe(502);
    expect((await res.json()).error).toBe("api_unreachable");
  });
});
