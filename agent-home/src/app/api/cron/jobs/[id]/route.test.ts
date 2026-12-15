import { beforeEach, describe, expect, it, vi } from "vitest";

const getPrincipal = vi.fn();
const apiClientForRequest = vi.fn();

vi.mock("@/lib/auth/principal", () => ({
  getPrincipal,
  apiClientForRequest,
}));

const { GET, PUT, DELETE } = await import("./route");
const { POST: PAUSE } = await import("./pause/route");
const { POST: RESUME } = await import("./resume/route");
const { POST: TRIGGER } = await import("./trigger/route");

const ADMIN = { userId: "u-1", role: "admin" };
const MEMBER = { userId: "u-2", role: "member" };

function ctx(id = "job-1") {
  return { params: Promise.resolve({ id }) };
}

describe("cron job admin BFF routes", () => {
  const client = {
    cronJob: vi.fn(),
    updateCronJob: vi.fn(),
    deleteCronJob: vi.fn(),
    pauseCronJob: vi.fn(),
    resumeCronJob: vi.fn(),
    triggerCronJob: vi.fn(),
  };

  beforeEach(() => {
    vi.clearAllMocks();
    getPrincipal.mockResolvedValue(ADMIN);
    apiClientForRequest.mockResolvedValue(client);
  });

  it("refuses unauthenticated and non-admin callers across routes", async () => {
    getPrincipal.mockResolvedValueOnce(null);
    expect((await GET(new Request("http://test/api/cron/jobs/job-1"), ctx())).status).toBe(401);

    getPrincipal.mockResolvedValueOnce(MEMBER);
    expect((await DELETE(new Request("http://test/api/cron/jobs/job-1", { method: "DELETE" }), ctx())).status).toBe(403);

    getPrincipal.mockResolvedValueOnce(MEMBER);
    expect((await PAUSE(new Request("http://test/api/cron/jobs/job-1/pause", { method: "POST" }), ctx())).status).toBe(403);
  });

  it("forwards GET, PUT, DELETE, pause, resume, and trigger with bound profile", async () => {
    client.cronJob.mockResolvedValue({ id: "job-1", name: "Daily" });
    const g = await GET(new Request("http://test/api/cron/jobs/job-1?agent=default"), ctx());
    expect(g.status).toBe(200);
    expect(apiClientForRequest).toHaveBeenCalledWith({ profile: "default" });
    expect(client.cronJob).toHaveBeenCalledWith("job-1");

    client.updateCronJob.mockResolvedValue({ id: "job-1", name: "Updated" });
    const p = await PUT(
      new Request("http://test/api/cron/jobs/job-1?agent=default", {
        method: "PUT",
        body: JSON.stringify({ updates: { name: "Updated" } }),
      }),
      ctx(),
    );
    expect(p.status).toBe(200);
    expect(client.updateCronJob).toHaveBeenCalledWith("job-1", { name: "Updated" });

    client.pauseCronJob.mockResolvedValue({ id: "job-1", state: "paused" });
    const pause = await PAUSE(
      new Request("http://test/api/cron/jobs/job-1/pause?agent=default", {
        method: "POST",
        body: JSON.stringify({ reason: "maintenance" }),
      }),
      ctx(),
    );
    expect(pause.status).toBe(200);
    expect(client.pauseCronJob).toHaveBeenCalledWith("job-1", "maintenance");

    client.resumeCronJob.mockResolvedValue({ id: "job-1", state: "active" });
    const res = await RESUME(new Request("http://test/api/cron/jobs/job-1/resume?agent=default", { method: "POST" }), ctx());
    expect(res.status).toBe(200);
    expect(client.resumeCronJob).toHaveBeenCalledWith("job-1");

    client.triggerCronJob.mockResolvedValue({ id: "job-1" });
    const trig = await TRIGGER(new Request("http://test/api/cron/jobs/job-1/trigger?agent=default", { method: "POST" }), ctx());
    expect(trig.status).toBe(200);
    expect(client.triggerCronJob).toHaveBeenCalledWith("job-1");

    client.deleteCronJob.mockResolvedValue({ ok: true });
    const del = await DELETE(new Request("http://test/api/cron/jobs/job-1?agent=default", { method: "DELETE" }), ctx());
    expect(del.status).toBe(200);
    expect(client.deleteCronJob).toHaveBeenCalledWith("job-1");
  });

  it("sends application/json content-type for updateCronJob and pauseCronJob with reason", async () => {
    const { HermesApiClient } = await import("@/lib/api/client");
    const fetchMock = vi.fn<(url: RequestInfo | URL, init?: RequestInit) => Promise<Response>>(
      async () => new Response(JSON.stringify({ id: "job-1" }), { status: 200 }),
    );
    vi.stubGlobal("fetch", fetchMock);
    try {
      const api = new HermesApiClient({ baseUrl: "http://upstream.test" });
      await api.updateCronJob("job-1", { name: "Renamed" });
      await api.pauseCronJob("job-1", "maintenance");
      expect(fetchMock).toHaveBeenCalledTimes(2);
      for (const [, init] of fetchMock.mock.calls) {
        const headers = new Headers(init?.headers);
        expect(headers.get("content-type")).toBe("application/json");
      }
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
