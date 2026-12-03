import { beforeEach, describe, expect, it, vi } from "vitest";

import { GET, PUT } from "@/app/api/goals/[goalId]/measurements/route";
import { HermesApiError } from "@/lib/api/client";
import type { Principal } from "@/types";

const getPrincipal = vi.fn<() => Promise<Principal | null>>();
const getGoalMeasurements = vi.fn<(goalId: string) => Promise<unknown>>();
const putGoalMeasurements = vi.fn<
  (
    goalId: string,
    payload: {
      weights?: Record<string, number>;
      child_weights?: Record<string, number>;
    },
  ) => Promise<unknown>
>();

vi.mock("@/lib/auth/principal", () => ({
  getPrincipal: () => getPrincipal(),
  apiClientForRequest: async () => ({ getGoalMeasurements, putGoalMeasurements }),
}));

function call(
  method: "GET" | "PUT",
  goalId: string,
  body?: unknown,
): Promise<Response> {
  const req = new Request(`http://home.test/api/goals/${goalId}/measurements`, {
    method,
    ...(body === undefined
      ? {}
      : { headers: { "content-type": "application/json" }, body: JSON.stringify(body) }),
  });
  const handler = method === "GET" ? GET : PUT;
  return handler(req, { params: Promise.resolve({ goalId }) }) as unknown as Promise<Response>;
}

describe("/api/goals/[goalId]/measurements", () => {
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

  it("GET is 401 without a principal and never calls upstream", async () => {
    getPrincipal.mockResolvedValue(null);
    const res = await call("GET", "g-1");
    expect(res.status).toBe(401);
    expect(getGoalMeasurements).not.toHaveBeenCalled();
  });

  it("GET forwards the goal id and returns the payload", async () => {
    getGoalMeasurements.mockResolvedValue({ metrics: [], children: [] });
    const res = await call("GET", "g-1");
    expect(res.status).toBe(200);
    expect(getGoalMeasurements).toHaveBeenCalledWith("g-1");
    expect(await res.json()).toEqual({ metrics: [], children: [] });
  });

  it("PUT is 401 without a principal", async () => {
    getPrincipal.mockResolvedValue(null);
    const res = await call("PUT", "g-1", { weights: { a: 100 } });
    expect(res.status).toBe(401);
    expect(putGoalMeasurements).not.toHaveBeenCalled();
  });

  it("PUT is 400 when neither weight map is present", async () => {
    const res = await call("PUT", "g-1", {});
    expect(res.status).toBe(400);
    expect(putGoalMeasurements).not.toHaveBeenCalled();
  });

  it("PUT forwards child_weights to the client", async () => {
    putGoalMeasurements.mockResolvedValue({ method: { has_method: true } });
    const res = await call("PUT", "g-1", { child_weights: { c1: 60, c2: 40 } });
    expect(res.status).toBe(200);
    expect(putGoalMeasurements).toHaveBeenCalledWith("g-1", {
      weights: undefined,
      child_weights: { c1: 60, c2: 40 },
    });
  });

  it("passes the upstream 403 for a viewer through", async () => {
    putGoalMeasurements.mockRejectedValue(
      new HermesApiError(403, "viewers cannot write"),
    );
    const res = await call("PUT", "g-1", { weights: { a: 100 } });
    expect(res.status).toBe(403);
    expect(await res.json()).toEqual({
      error: "api_error",
      detail: "viewers cannot write",
    });
  });

  it("maps an unreachable AI layer to 502", async () => {
    getGoalMeasurements.mockRejectedValue(new Error("fetch failed"));
    const res = await call("GET", "g-1");
    expect(res.status).toBe(502);
    expect((await res.json()).error).toBe("api_unreachable");
  });
});
