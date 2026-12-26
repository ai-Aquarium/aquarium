import { afterEach, describe, expect, it, vi } from "vitest";

import { GET } from "@/app/api/work-queue/route";
import { GET as getMyPosition } from "@/app/api/work-queue/my-position/route";
import { POST as postPriority } from "@/app/api/work-queue/[id]/priority/route";
import { POST as postCancel } from "@/app/api/work-queue/[id]/cancel/route";
import { PUT as putSettings } from "@/app/api/work-queue/settings/route";
import { HermesApiError } from "@/lib/api/client";

const mockPrincipal = vi.fn();
const mockClient = {
  workQueue: vi.fn(),
  workQueueMyPosition: vi.fn(),
  setWorkQueuePriority: vi.fn(),
  cancelWorkQueueUnit: vi.fn(),
  updateWorkQueueSettings: vi.fn(),
};

vi.mock("@/lib/auth/principal", () => ({
  getPrincipal: () => mockPrincipal(),
  apiClientForRequest: async () => mockClient,
}));

describe("work-queue BFF routes", () => {
  afterEach(() => {
    vi.clearAllMocks();
  });

  it("refuses unauthenticated callers on GET and non-admins on mutations", async () => {
    mockPrincipal.mockResolvedValueOnce(null);
    expect((await GET()).status).toBe(401);

    mockPrincipal.mockResolvedValueOnce(null);
    expect(
      (await getMyPosition(new Request("http://localhost/api/work-queue/my-position"))).status,
    ).toBe(401);

    mockPrincipal.mockResolvedValueOnce({ id: "u-1", role: "member", email: "m@example.com" });
    mockClient.workQueue.mockResolvedValueOnce({ enabled: true, read_only: true, resources: [] });
    expect((await GET()).status).toBe(200);

    mockPrincipal.mockResolvedValueOnce({ id: "u-2", role: "viewer", email: "v@example.com" });
    mockClient.workQueueMyPosition.mockResolvedValueOnce({ waiting: [] });
    expect(
      (
        await getMyPosition(
          new Request("http://localhost/api/work-queue/my-position?resource=app-build"),
        )
      ).status,
    ).toBe(200);
    expect(mockClient.workQueueMyPosition).toHaveBeenCalledWith("app-build");

    mockPrincipal.mockResolvedValueOnce({ id: "u-1", role: "member", email: "m@example.com" });
    expect(
      (
        await postCancel(
          new Request("http://localhost/api/work-queue/w-1/cancel", { method: "POST" }),
          { params: Promise.resolve({ id: "w-1" }) },
        )
      ).status,
    ).toBe(403);

    mockPrincipal.mockResolvedValueOnce({ id: "u-2", role: "viewer", email: "v@example.com" });
    expect(
      (
        await putSettings(
          new Request("http://localhost/api/work-queue/settings", {
            method: "PUT",
            body: JSON.stringify({ max_running: 6 }),
          }),
        )
      ).status,
    ).toBe(403);
  });

  it("validates priority and settings bounds with 422", async () => {
    mockPrincipal.mockResolvedValue({ id: "u-0", role: "owner", email: "o@example.com" });

    const badPriority = await postPriority(
      new Request("http://localhost/api/work-queue/w-1/priority", {
        method: "POST",
        body: JSON.stringify({ priority: 9 }),
      }),
      { params: Promise.resolve({ id: "w-1" }) },
    );
    expect(badPriority.status).toBe(422);

    const badSettings = await putSettings(
      new Request("http://localhost/api/work-queue/settings", {
        method: "PUT",
        body: JSON.stringify({ max_running: 99 }),
      }),
    );
    expect(badSettings.status).toBe(422);
  });

  it("preserves upstream 409 not_waiting on priority/cancel", async () => {
    mockPrincipal.mockResolvedValue({ id: "u-0", role: "admin", email: "a@example.com" });
    mockClient.cancelWorkQueueUnit.mockRejectedValueOnce(
      new HermesApiError(409, "not waiting", { error: "not_waiting", detail: "Already started" }),
    );

    const res = await postCancel(
      new Request("http://localhost/api/work-queue/w-1/cancel", { method: "POST" }),
      { params: Promise.resolve({ id: "w-1" }) },
    );
    expect(res.status).toBe(409);
    expect(await res.json()).toEqual({ error: "not_waiting", detail: "Already started" });
  });

  it("forwards valid admin requests to HermesApiClient", async () => {
    mockPrincipal.mockResolvedValue({ id: "u-0", role: "owner", email: "o@example.com" });
    mockClient.workQueue.mockResolvedValueOnce({ enabled: true, capacity: 4 });
    const getRes = await GET();
    expect(getRes.status).toBe(200);
    expect(await getRes.json()).toEqual({ enabled: true, capacity: 4 });

    mockClient.setWorkQueuePriority.mockResolvedValueOnce({ unit: { id: "w-1", priority: 1 } });
    const prioRes = await postPriority(
      new Request("http://localhost/api/work-queue/w-1/priority", {
        method: "POST",
        body: JSON.stringify({ priority: 1 }),
      }),
      { params: Promise.resolve({ id: "w-1" }) },
    );
    expect(prioRes.status).toBe(200);
    expect(mockClient.setWorkQueuePriority).toHaveBeenCalledWith("w-1", 1);
  });
});
