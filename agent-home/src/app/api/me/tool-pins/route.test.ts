/**
 * BFF route tests for GET/PUT /api/me/tool-pins.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

import { GET, PUT } from "@/app/api/me/tool-pins/route";
import type { Principal, ToolPinsResponse } from "@/types";

const getPrincipal = vi.fn<() => Promise<Principal | null>>();
const myToolPins = vi.fn<() => Promise<ToolPinsResponse>>();
const setMyToolPins = vi.fn<(pins: string[]) => Promise<ToolPinsResponse>>();

vi.mock("@/lib/auth/principal", () => ({
  getPrincipal: () => getPrincipal(),
  apiClientForRequest: async () => ({
    myToolPins,
    setMyToolPins,
    forwardIdempotencyKey: vi.fn(),
  }),
}));

vi.mock("next/headers", () => ({
  headers: async () => new Headers(),
}));

const MEMBER: Principal = {
  user_id: "ada",
  display: "Ada",
  role: "member",
  channels: [],
  is_owner: false,
};

describe("/api/me/tool-pins", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getPrincipal.mockResolvedValue(MEMBER);
    myToolPins.mockResolvedValue({ pins: ["t1", "t2"] });
    setMyToolPins.mockResolvedValue({ pins: ["t2", "t1"] });
  });

  it("GET returns 401 when unauthenticated", async () => {
    getPrincipal.mockResolvedValue(null);
    const res = await GET();
    expect(res.status).toBe(401);
    expect(myToolPins).not.toHaveBeenCalled();
  });

  it("GET relays the caller's tool pins", async () => {
    const res = await GET();
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ pins: ["t1", "t2"] });
  });

  it("PUT rejects non-array or non-string pins with 400", async () => {
    const bad1 = await PUT(
      new Request("http://localhost/api/me/tool-pins", {
        method: "PUT",
        body: JSON.stringify({ pins: "nope" }),
      }),
    );
    expect(bad1.status).toBe(400);

    const bad2 = await PUT(
      new Request("http://localhost/api/me/tool-pins", {
        method: "PUT",
        body: JSON.stringify({ pins: [1, 2] }),
      }),
    );
    expect(bad2.status).toBe(400);
    expect(setMyToolPins).not.toHaveBeenCalled();
  });

  it("PUT forwards valid pins and returns saved list", async () => {
    const res = await PUT(
      new Request("http://localhost/api/me/tool-pins", {
        method: "PUT",
        body: JSON.stringify({ pins: ["t2", "t1"] }),
      }),
    );
    expect(res.status).toBe(200);
    expect(setMyToolPins).toHaveBeenCalledWith(["t2", "t1"]);
    expect(await res.json()).toEqual({ pins: ["t2", "t1"] });
  });
});
