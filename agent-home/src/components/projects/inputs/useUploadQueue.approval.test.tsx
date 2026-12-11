// @vitest-environment jsdom
/**
 * Big files (over the no-approval limit) in one drop share one approval
 * request, wait for it without holding an upload slot, then upload naming
 * the approval; small files in the same drop go up at once.
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { UploadFn } from "@/components/projects/inputs/uploadProjectFile";
import { useUploadQueue } from "@/components/projects/inputs/useUploadQueue";

const MB = 1024 * 1024;
const requestUploadApproval = vi.fn();
const waitForUploadApproval = vi.fn();

vi.mock("@/lib/chat/upload-limit-client", () => ({
  uploadLimits: async () => ({ maxBytes: 1 * MB, approvedMaxBytes: 3 * MB }),
}));
vi.mock("@/lib/uploads/approval-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/uploads/approval-client")>()),
  requestUploadApproval: (...a: unknown[]) => requestUploadApproval(...a),
  waitForUploadApproval: (...a: unknown[]) => waitForUploadApproval(...a),
}));

const sized = (name: string, size: number) => new File([new Uint8Array(size)], name);

const ok: UploadFn = async (req) => ({
  ok: true,
  status: 200,
  data: { kind: req.kind, ref: `p/${req.file.name}`, profile: "default", label: req.file.name },
  error: null,
});

describe("useUploadQueue approvals", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    requestUploadApproval.mockResolvedValue({ id: "ua_1", status: "pending", files: [], total_bytes: 0 });
  });

  it("asks once for the drop's big files and uploads them with the approval", async () => {
    let approve: (v: unknown) => void = () => {};
    waitForUploadApproval.mockReturnValue(new Promise((r) => (approve = r)));
    const upload = vi.fn(ok);
    const { result } = renderHook(() => useUploadQueue({ upload, autoUploadSlug: "atlas" }));
    act(() => {
      result.current.add([sized("a.mov", 2 * MB), sized("b.mov", 2 * MB), sized("small.txt", 10)]);
    });
    await waitFor(() => expect(requestUploadApproval).toHaveBeenCalledTimes(1));
    expect(requestUploadApproval).toHaveBeenCalledWith("project", "atlas", [
      { name: "a.mov", size: 2 * MB },
      { name: "b.mov", size: 2 * MB },
    ]);
    await waitFor(() => expect(upload).toHaveBeenCalledTimes(1));
    expect(upload.mock.calls[0][0].file.name).toBe("small.txt");
    expect(upload.mock.calls[0][0].approvalId).toBeUndefined();
    await waitFor(() =>
      expect(result.current.items.filter((i) => i.awaitingApproval).map((i) => i.file.name)).toEqual([
        "a.mov",
        "b.mov",
      ]),
    );

    await act(async () => approve({ id: "ua_1", status: "approved", files: [], total_bytes: 0 }));
    await waitFor(() => expect(upload).toHaveBeenCalledTimes(3));
    const big = upload.mock.calls.slice(1).map((c) => [c[0].file.name, c[0].approvalId]);
    expect(big).toEqual([
      ["a.mov", "ua_1"],
      ["b.mov", "ua_1"],
    ]);
    expect(result.current.items.every((i) => i.status === "done")).toBe(true);
  });

  it("fails the big files when the approval is denied, and refuses over the hard limit", async () => {
    waitForUploadApproval.mockResolvedValue({ id: "ua_1", status: "denied", files: [], total_bytes: 0 });
    const upload = vi.fn(ok);
    const { result } = renderHook(() => useUploadQueue({ upload, autoUploadSlug: "atlas" }));
    act(() => {
      result.current.add([sized("a.mov", 2 * MB), sized("huge.mov", 4 * MB)]);
    });
    await waitFor(() => expect(result.current.items.every((i) => i.status === "failed")).toBe(true));
    const errors = Object.fromEntries(result.current.items.map((i) => [i.file.name, i.error]));
    expect(errors["a.mov"]).toMatch(/declined/);
    expect(errors["huge.mov"]).toMatch(/Over the 3 MB upload limit/);
    expect(upload).not.toHaveBeenCalled();
  });
});
