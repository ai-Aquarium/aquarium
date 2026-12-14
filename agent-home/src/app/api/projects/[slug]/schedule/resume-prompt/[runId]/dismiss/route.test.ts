import { beforeEach, describe, expect, it, vi } from "vitest";

const dismissScheduleResumePrompt = vi.fn();

vi.mock("@/app/api/projects/hermes-bridge", () => ({
  withPrincipal: async (fn: (client: { dismissScheduleResumePrompt: typeof dismissScheduleResumePrompt }) => Promise<unknown>) => {
    const data = await fn({ dismissScheduleResumePrompt });
    return new Response(JSON.stringify(data), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  },
}));

const { POST } = await import("./route");

beforeEach(() => {
  vi.clearAllMocks();
});

describe("POST /api/projects/[slug]/schedule/resume-prompt/[runId]/dismiss", () => {
  it("proxies dismissal to the upstream project schedule resume-prompt dismiss endpoint", async () => {
    dismissScheduleResumePrompt.mockResolvedValueOnce({
      dismissed: true,
      project_id: "proj_54",
      run_id: "run_1",
    });
    const req = new Request("http://localhost/api/projects/p54/schedule/resume-prompt/run_1/dismiss", {
      method: "POST",
    });
    const res = await POST(req, { params: Promise.resolve({ slug: "p54", runId: "run_1" }) });
    expect(res.status).toBe(200);
    expect(dismissScheduleResumePrompt).toHaveBeenCalledWith("p54", "run_1");
  });
});
