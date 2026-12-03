import { beforeEach, describe, expect, it, vi } from "vitest";

import { POST } from "@/app/api/goals/[goalId]/metrics/route";
import { HermesApiError } from "@/lib/api/client";
import type { Principal } from "@/types";

const getPrincipal = vi.fn<() => Promise<Principal | null>>();
const addGoalMetric = vi.fn<
  (goalId: string, input: Record<string, unknown>) => Promise<unknown>
>();

vi.mock("@/lib/auth/principal", () => ({
  getPrincipal: () => getPrincipal(),
  apiClientForRequest: async () => ({ addGoalMetric }),
}));

function post(goalId: string, body: unknown): Promise<Response> {
  return POST(
    new Request(`http://home.test/api/goals/${goalId}/metrics`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    }),
    { params: Promise.resolve({ goalId }) },
  ) as unknown as Promise<Response>;
}

describe("POST /api/goals/[goalId]/metrics", () => {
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

  it("is 401 without a principal", async () => {
    getPrincipal.mockResolvedValue(null);
    const res = await post("g-1", { name: "revenue" });
    expect(res.status).toBe(401);
    expect(addGoalMetric).not.toHaveBeenCalled();
  });

  it("is 400 without a metric name", async () => {
    const res = await post("g-1", { target: 10 });
    expect(res.status).toBe(400);
    expect(addGoalMetric).not.toHaveBeenCalled();
  });

  it("trims the name and forwards the fields", async () => {
    addGoalMetric.mockResolvedValue({ metric: { name: "revenue" } });
    const res = await post("g-1", {
      name: "  revenue  ",
      target: 100,
      unit: "usd",
      direction: "at_least",
      cadence: "weekly",
    });
    expect(res.status).toBe(200);
    expect(addGoalMetric).toHaveBeenCalledWith("g-1", {
      name: "revenue",
      target: 100,
      unit: "usd",
      direction: "at_least",
      cadence: "weekly",
    });
  });

  it("passes an upstream 400 through", async () => {
    addGoalMetric.mockRejectedValue(
      new HermesApiError(400, "unknown direction 'up'"),
    );
    const res = await post("g-1", { name: "m", direction: "up" });
    expect(res.status).toBe(400);
    expect((await res.json()).detail).toBe("unknown direction 'up'");
  });
});
