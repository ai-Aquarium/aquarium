import { describe, expect, it, vi } from "vitest";

const mockRequest = vi.fn();

vi.mock("@/app/api/projects/hermes-bridge", async () => {
  const actual = await vi.importActual<typeof import("@/app/api/projects/hermes-bridge")>(
    "@/app/api/projects/hermes-bridge",
  );
  return {
    ...actual,
    withPrincipal: async (fn: (client: { request: typeof mockRequest }) => Promise<unknown>) => {
      const data = await fn({ request: mockRequest });
      const { NextResponse } = await import("next/server");
      return NextResponse.json(data);
    },
  };
});

import { POST as adoptPost } from "@/app/api/tools/hosting/adopt/route";
import { GET as hostingGet } from "@/app/api/tools/apps/[name]/hosting/route";

describe("External adoption BFF routes", () => {
  it("rejects adopt without explicit C6 approved=true", async () => {
    const req = new Request("http://localhost/api/tools/hosting/adopt", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ name: "my-app", approved: false }),
    });
    const res = await adoptPost(req);
    expect(res.status).toBe(400);
    expect(await res.json()).toMatchObject({ error: "approval_required" });
  });

  it("rejects adopt with invalid slug", async () => {
    const req = new Request("http://localhost/api/tools/hosting/adopt", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ name: "../bad", approved: true }),
    });
    const res = await adoptPost(req);
    expect(res.status).toBe(400);
    expect(await res.json()).toMatchObject({ error: "bad_name" });
  });

  it("proxies valid adopt request to /api/tools-hosting/adopt", async () => {
    mockRequest.mockResolvedValueOnce({ tool: { name: "my-app" }, hosting: { components: [] } });
    const req = new Request("http://localhost/api/tools/hosting/adopt", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        name: "my-app",
        approved: true,
        public_url: "https://my-app.example.com",
        components: [{ role: "worker", provider: "railway", resource_ref: "svc_1" }],
      }),
    });
    const res = await adoptPost(req);
    expect(res.status).toBe(200);
    expect(mockRequest).toHaveBeenCalledWith(
      "/api/tools-hosting/adopt",
      expect.objectContaining({ method: "POST" }),
    );
  });

  it("proxies GET /api/tools/apps/[name]/hosting to /api/tools/{name}/hosting", async () => {
    mockRequest.mockResolvedValueOnce({ hosting: null });
    const req = new Request("http://localhost/api/tools/apps/my-app/hosting?mode=prod");
    const res = await hostingGet(req, { params: Promise.resolve({ name: "my-app" }) });
    expect(res.status).toBe(200);
    expect(mockRequest).toHaveBeenCalledWith("/api/tools/my-app/hosting?mode=prod");
  });
});
