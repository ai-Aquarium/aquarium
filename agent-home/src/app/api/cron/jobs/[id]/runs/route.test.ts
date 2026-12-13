/** BFF tests for a scheduled job's run history (`/api/cron/jobs/[id]/runs`). */
import { beforeEach, describe, expect, it, vi } from "vitest";

import { GET } from "@/app/api/cron/jobs/[id]/runs/route";
import { HermesApiError } from "@/lib/api/client";
import type { Principal } from "@/types";

const getPrincipal = vi.fn<() => Promise<Principal | null>>();
const boundProfiles: Array<string | undefined> = [];
const client = { cronJobRuns: vi.fn() };

vi.mock("@/lib/auth/principal", () => ({
  getPrincipal: () => getPrincipal(),
  apiClientForRequest: async (opts: { profile?: string } = {}) => {
    boundProfiles.push(opts.profile);
    return client;
  },
}));

const who = (role: Principal["role"], is_owner = false): Principal => ({
  user_id: role,
  display: role,
  role,
  channels: [],
  is_owner,
});
const get = (id: string, query = "") =>
  GET(new Request(`http://x/api/cron/jobs/${id}/runs${query}`), { params: Promise.resolve({ id }) });

describe("GET /api/cron/jobs/[id]/runs", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    boundProfiles.length = 0;
  });

  it("refuses the signed-out (401) and members/viewers (403) without calling upstream", async () => {
    getPrincipal.mockResolvedValue(null);
    expect((await get("j1")).status).toBe(401);
    for (const role of ["member", "viewer"] as const) {
      getPrincipal.mockResolvedValue(who(role));
      expect((await get("j1")).status).toBe(403);
    }
    expect(client.cronJobRuns).not.toHaveBeenCalled();
  });

  it("lets owners and admins read, bound to the job's profile from ?agent=", async () => {
    const body = { runs: [{ id: "cron_j1_1", started_at: 1 }], limit: 20 };
    client.cronJobRuns.mockResolvedValue(body);
    for (const principal of [who("admin"), who("owner"), who("member", true)]) {
      getPrincipal.mockResolvedValue(principal);
      const res = await get("j1", "?agent=writer");
      expect(res.status).toBe(200);
      expect(await res.json()).toEqual(body);
    }
    expect(boundProfiles).toEqual(["writer", "writer", "writer"]);
    expect(client.cronJobRuns).toHaveBeenCalledWith("j1", 20);
  });

  it("clamps the limit and keeps the session profile without ?agent=", async () => {
    getPrincipal.mockResolvedValue(who("admin"));
    client.cronJobRuns.mockResolvedValue({ runs: [], limit: 100 });
    await get("j1", "?limit=500");
    expect(client.cronJobRuns).toHaveBeenLastCalledWith("j1", 100);
    expect(boundProfiles).toEqual([undefined]);
  });

  it("replays an upstream refusal", async () => {
    getPrincipal.mockResolvedValue(who("admin"));
    client.cronJobRuns.mockRejectedValue(new HermesApiError(403, "Admin only"));
    expect((await get("j1", "?agent=other")).status).toBe(403);
  });
});
