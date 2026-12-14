import { describe, expect, it, vi } from "vitest";

const pauseProjectSchedule = vi.fn();
const resumeProjectSchedule = vi.fn();

vi.mock("../../../hermes-bridge", () => ({
  readBody: async (req: Request) => {
    try {
      return (await req.json()) as Record<string, unknown>;
    } catch {
      return {};
    }
  },
  withPrincipal: async (fn: (client: { pauseProjectSchedule: typeof pauseProjectSchedule; resumeProjectSchedule: typeof resumeProjectSchedule }) => Promise<unknown>) => {
    const data = await fn({ pauseProjectSchedule, resumeProjectSchedule });
    return new Response(JSON.stringify(data), { status: 200, headers: { "content-type": "application/json" } });
  },
}));

const { POST: pausePOST } = await import("./route");
const { POST: resumePOST } = await import("../resume/route");

describe("POST /api/projects/[slug]/schedule/pause & resume", () => {
  it("returns 422 when pause reason is missing, blank, too short, or >200 chars", async () => {
    for (const reason of [undefined, "", "   ", "ab", "x".repeat(201)]) {
      const req = new Request("http://localhost/api/projects/p54/schedule/pause", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(reason === undefined ? {} : { reason }),
      });
      const res = await pausePOST(req, { params: Promise.resolve({ slug: "p54" }) });
      expect(res.status).toBe(422);
    }
    expect(pauseProjectSchedule).not.toHaveBeenCalled();
  });

  it("proxies trimmed pause reason and resume to the registry client", async () => {
    pauseProjectSchedule.mockResolvedValueOnce({ paused: true, paused_reason: "Waiting for test run" });
    const pauseReq = new Request("http://localhost/api/projects/p54/schedule/pause", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ reason: "  Waiting for test run  " }),
    });
    const pauseRes = await pausePOST(pauseReq, { params: Promise.resolve({ slug: "p54" }) });
    expect(pauseRes.status).toBe(200);
    expect(pauseProjectSchedule).toHaveBeenCalledWith("p54", "Waiting for test run");

    resumeProjectSchedule.mockResolvedValueOnce({ paused: false });
    const resumeReq = new Request("http://localhost/api/projects/p54/schedule/resume", { method: "POST" });
    const resumeRes = await resumePOST(resumeReq, { params: Promise.resolve({ slug: "p54" }) });
    expect(resumeRes.status).toBe(200);
    expect(resumeProjectSchedule).toHaveBeenCalledWith("p54");
  });
});
