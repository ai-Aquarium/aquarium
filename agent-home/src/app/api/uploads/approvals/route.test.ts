/**
 * BFF upload approvals: anyone signed in asks; the requester or an admin
 * reads; only owner/admin answers. Python is the authority (mocked here).
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

import { GET, POST as DECIDE } from "@/app/api/uploads/approvals/[id]/route";
import { POST as ASK } from "@/app/api/uploads/approvals/route";
import { HermesApiError } from "@/lib/api/client";
import type { Principal } from "@/types";

const getPrincipal = vi.fn<() => Promise<Principal | null>>();
const request = vi.fn<(path: string, init: unknown) => Promise<unknown>>();

vi.mock("@/lib/auth/principal", () => ({
  getPrincipal: () => getPrincipal(),
  apiClientForRequest: async () => ({
    request,
    uploadStorage: async () => ({ free_bytes: null, max_bytes: 250 * 1024 * 1024 }),
  }),
}));

const member: Principal = { user_id: "mia", display: "Mia", role: "member", channels: [], is_owner: false };
const admin: Principal = { ...member, user_id: "ann", role: "admin" };

const json = (body: unknown) =>
  new Request("http://home.test/api/uploads/approvals", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
const ctx = (id: string) => ({ params: Promise.resolve({ id }) });

describe("/api/uploads/approvals", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getPrincipal.mockResolvedValue(member);
    request.mockResolvedValue({ id: "ua_1", status: "pending" });
  });

  it("forwards one request for the operation's files", async () => {
    const res = await ASK(json({ surface: "chat", target: "s1", files: [{ name: "a.mov", size: 2 }] }));
    expect(res.status).toBe(200);
    expect(request).toHaveBeenCalledWith("/api/upload-approvals", {
      method: "POST",
      // The box's effective no-approval limit goes along (it may be a lower legacy override).
      json: {
        surface: "chat",
        target: "s1",
        files: [{ name: "a.mov", size: 2 }],
        no_approval_max_bytes: 250 * 1024 * 1024,
      },
    });
  });

  it("refuses a malformed request and signed-out callers", async () => {
    expect((await ASK(json({ surface: "email", files: [{ name: "a", size: 1 }] }))).status).toBe(400);
    expect((await ASK(json({ surface: "chat", files: [] }))).status).toBe(400);
    getPrincipal.mockResolvedValue(null);
    expect((await ASK(json({ surface: "chat", files: [{ name: "a", size: 1 }] }))).status).toBe(401);
    expect(request).not.toHaveBeenCalled();
  });

  it("passes the upstream status through (413 over the hard limit)", async () => {
    request.mockRejectedValue(new HermesApiError(413, "too big", { detail: "a.mov is over the largest upload allowed" }));
    const res = await ASK(json({ surface: "chat", files: [{ name: "a.mov", size: 9 }] }));
    expect(res.status).toBe(413);
    expect(((await res.json()) as { detail: string }).detail).toMatch(/over the largest upload/);
  });

  it("reads a request's status", async () => {
    const res = await GET(new Request("http://home.test"), ctx("ua_1"));
    expect(res.status).toBe(200);
    expect(request).toHaveBeenCalledWith("/api/upload-approvals/ua_1", { method: "GET" });
    expect((await GET(new Request("http://home.test"), ctx("../x"))).status).toBe(404);
  });

  it("lets only owner/admin approve or deny", async () => {
    expect((await DECIDE(json({ decision: "approve" }), ctx("ua_1"))).status).toBe(403);
    getPrincipal.mockResolvedValue(admin);
    expect((await DECIDE(json({ decision: "maybe" }), ctx("ua_1"))).status).toBe(400);
    const res = await DECIDE(json({ decision: "deny" }), ctx("ua_1"));
    expect(res.status).toBe(200);
    expect(request).toHaveBeenCalledWith("/api/upload-approvals/ua_1/decision", {
      method: "POST",
      json: { approve: false },
    });
  });
});
