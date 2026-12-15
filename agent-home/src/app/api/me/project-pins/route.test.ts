/**
 * BFF route tests for GET/PUT /api/me/project-pins.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

import { GET, PUT } from "@/app/api/me/project-pins/route";
import type { Principal, ProjectPinsResponse } from "@/types";

const getPrincipal = vi.fn<() => Promise<Principal | null>>();
const myProjectPins = vi.fn<() => Promise<ProjectPinsResponse>>();
const setMyProjectPins = vi.fn<(pins: string[]) => Promise<ProjectPinsResponse>>();

vi.mock("@/lib/auth/principal", () => ({
  getPrincipal: () => getPrincipal(),
  apiClientForRequest: async () => ({
    myProjectPins,
    setMyProjectPins,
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

describe("/api/me/project-pins", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getPrincipal.mockResolvedValue(MEMBER);
    myProjectPins.mockResolvedValue({ pins: ["t1", "t2"], projects: [] });
    setMyProjectPins.mockResolvedValue({ pins: ["t2", "t1"], projects: [] });
  });

  it("GET returns 401 when unauthenticated", async () => {
    getPrincipal.mockResolvedValue(null);
    const res = await GET();
    expect(res.status).toBe(401);
    expect(myProjectPins).not.toHaveBeenCalled();
  });

  it("GET relays the caller's tool pins", async () => {
    const res = await GET();
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ pins: ["t1", "t2"], projects: [] });
  });

  it("PUT rejects non-array or non-string pins with 400", async () => {
    const bad1 = await PUT(
      new Request("http://localhost/api/me/project-pins", {
        method: "PUT",
        body: JSON.stringify({ pins: "nope" }),
      }),
    );
    expect(bad1.status).toBe(400);

    const bad2 = await PUT(
      new Request("http://localhost/api/me/project-pins", {
        method: "PUT",
        body: JSON.stringify({ pins: [1, 2] }),
      }),
    );
    expect(bad2.status).toBe(400);
    expect(setMyProjectPins).not.toHaveBeenCalled();
  });

  it("PUT forwards valid pins and returns saved list", async () => {
    const res = await PUT(
      new Request("http://localhost/api/me/project-pins", {
        method: "PUT",
        body: JSON.stringify({ pins: ["t2", "t1"], projects: [] }),
      }),
    );
    expect(res.status).toBe(200);
    expect(setMyProjectPins).toHaveBeenCalledWith(["t2", "t1"]);
    expect(await res.json()).toEqual({ pins: ["t2", "t1"], projects: [] });
  });
});
