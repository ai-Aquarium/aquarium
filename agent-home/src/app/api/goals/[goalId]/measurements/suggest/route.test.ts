import { beforeEach, describe, expect, it, vi } from "vitest";

import { GET } from "@/app/api/goals/[goalId]/measurements/suggest/route";
import { HermesApiError } from "@/lib/api/client";
import type { Principal } from "@/types";

const getPrincipal = vi.fn<() => Promise<Principal | null>>();
const suggestGoalMeasurements = vi.fn<(goalId: string) => Promise<unknown>>();

vi.mock("@/lib/auth/principal", () => ({
  getPrincipal: () => getPrincipal(),
  apiClientForRequest: async () => ({ suggestGoalMeasurements }),
}));

function get(goalId: string): Promise<Response> {
  return GET(
    new Request(`http://home.test/api/goals/${goalId}/measurements/suggest`),
    { params: Promise.resolve({ goalId }) },
  ) as unknown as Promise<Response>;
}

describe("GET /api/goals/[goalId]/measurements/suggest", () => {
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
    expect(suggestGoalMeasurements).not.toHaveBeenCalled();
  });

  it("forwards the goal id and returns the suggestion", async () => {
    suggestGoalMeasurements.mockResolvedValue({
      weights: { revenue: 100 },
      child_weights: {},
    });
    const res = await get("g-1");
    expect(res.status).toBe(200);
    expect(suggestGoalMeasurements).toHaveBeenCalledWith("g-1");
    expect(await res.json()).toEqual({
      weights: { revenue: 100 },
      child_weights: {},
    });
  });

  it("passes the upstream 404 through", async () => {
    suggestGoalMeasurements.mockRejectedValue(
      new HermesApiError(404, "Goal not found"),
    );
    const res = await get("g-missing");
    expect(res.status).toBe(404);
  });
});
