import { beforeEach, describe, expect, it, vi } from "vitest";

const getPrincipal = vi.fn();
const dismissNeedsYou = vi.fn();
const apiClientForRequest = vi.fn(async () => ({ dismissNeedsYou }));

vi.mock("@/lib/auth/principal", () => ({
  getPrincipal,
  apiClientForRequest,
}));

const { POST } = await import("./route");

beforeEach(() => {
  vi.clearAllMocks();
});

describe("POST /api/needs-you/[id]/dismiss", () => {
  it("returns 401 when unauthenticated", async () => {
    getPrincipal.mockResolvedValueOnce(null);
    const req = new Request("http://localhost/api/needs-you/schedule_resume%3Ap54%3Arun_1/dismiss", {
      method: "POST",
    });
    const res = await POST(req, { params: Promise.resolve({ id: "schedule_resume:p54:run_1" }) });
    expect(res.status).toBe(401);
    expect(dismissNeedsYou).not.toHaveBeenCalled();
  });

  it("proxies dismissal to the upstream Hermes API with optional target profile", async () => {
    getPrincipal.mockResolvedValueOnce({ userId: "u1", role: "member" });
    dismissNeedsYou.mockResolvedValueOnce({ dismissed: true });
    const req = new Request("http://localhost/api/needs-you/schedule_resume%3Ap54%3Arun_1/dismiss?profile=writer", {
      method: "POST",
    });
    const res = await POST(req, { params: Promise.resolve({ id: "schedule_resume:p54:run_1" }) });
    expect(res.status).toBe(200);
    expect(apiClientForRequest).toHaveBeenCalledWith({ profile: "writer" });
    expect(dismissNeedsYou).toHaveBeenCalledWith("schedule_resume:p54:run_1");
  });
});
