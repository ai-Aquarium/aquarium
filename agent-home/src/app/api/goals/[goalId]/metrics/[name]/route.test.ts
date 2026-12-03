import { beforeEach, describe, expect, it, vi } from "vitest";

import { DELETE, PATCH } from "@/app/api/goals/[goalId]/metrics/[name]/route";
import { POST as PRIMARY } from "@/app/api/goals/[goalId]/metrics/[name]/primary/route";
import { HermesApiError } from "@/lib/api/client";
import type { Principal } from "@/types";

const getPrincipal = vi.fn<() => Promise<Principal | null>>();
const updateGoalMetric = vi.fn<
  (goalId: string, name: string, patch: Record<string, unknown>) => Promise<unknown>
>();
const deleteGoalMetric = vi.fn<
  (goalId: string, name: string) => Promise<unknown>
>();
const setGoalPrimaryMetric = vi.fn<
  (goalId: string, name: string) => Promise<unknown>
>();

vi.mock("@/lib/auth/principal", () => ({
  getPrincipal: () => getPrincipal(),
  apiClientForRequest: async () => ({
    updateGoalMetric,
    deleteGoalMetric,
    setGoalPrimaryMetric,
  }),
}));

const params = (goalId: string, name: string) => ({
  params: Promise.resolve({ goalId, name }),
});

function call(
  method: "PATCH" | "DELETE" | "PRIMARY",
  goalId: string,
  name: string,
  body?: unknown,
): Promise<Response> {
  const url = `http://home.test/api/goals/${goalId}/metrics/${name}`;
  if (method === "PRIMARY") {
    return PRIMARY(
      new Request(`${url}/primary`, { method: "POST" }),
      params(goalId, name),
    ) as unknown as Promise<Response>;
  }
  const req = new Request(url, {
    method,
    ...(body === undefined
      ? {}
      : {
          headers: { "content-type": "application/json" },
          body: JSON.stringify(body),
        }),
  });
  const handler = method === "PATCH" ? PATCH : DELETE;
  return handler(req, params(goalId, name)) as unknown as Promise<Response>;
}

describe("/api/goals/[goalId]/metrics/[name]", () => {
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

  it("PATCH is 401 without a principal", async () => {
    getPrincipal.mockResolvedValue(null);
    const res = await call("PATCH", "g-1", "m", { target: 5 });
    expect(res.status).toBe(401);
    expect(updateGoalMetric).not.toHaveBeenCalled();
  });

  it("PATCH forwards the partial update for the named metric", async () => {
    updateGoalMetric.mockResolvedValue({ metric: { name: "m" } });
    const res = await call("PATCH", "g-1", "m", { target: null, cadence: "weekly" });
    expect(res.status).toBe(200);
    expect(updateGoalMetric).toHaveBeenCalledWith("g-1", "m", {
      target: null,
      cadence: "weekly",
    });
  });

  it("DELETE forwards and returns the upstream result", async () => {
    deleteGoalMetric.mockResolvedValue({ deleted: "m" });
    const res = await call("DELETE", "g-1", "m");
    expect(res.status).toBe(200);
    expect(deleteGoalMetric).toHaveBeenCalledWith("g-1", "m");
    expect(await res.json()).toEqual({ deleted: "m" });
  });

  it("DELETE passes a 404 for a missing metric through", async () => {
    deleteGoalMetric.mockRejectedValue(new HermesApiError(404, "Metric not found"));
    const res = await call("DELETE", "g-1", "gone");
    expect(res.status).toBe(404);
    expect((await res.json()).detail).toBe("Metric not found");
  });

  it("PRIMARY is 401 without a principal", async () => {
    getPrincipal.mockResolvedValue(null);
    const res = await call("PRIMARY", "g-1", "m");
    expect(res.status).toBe(401);
    expect(setGoalPrimaryMetric).not.toHaveBeenCalled();
  });

  it("PRIMARY forwards the named metric", async () => {
    setGoalPrimaryMetric.mockResolvedValue({ primary: "m" });
    const res = await call("PRIMARY", "g-1", "m");
    expect(res.status).toBe(200);
    expect(setGoalPrimaryMetric).toHaveBeenCalledWith("g-1", "m");
    expect(await res.json()).toEqual({ primary: "m" });
  });
});
