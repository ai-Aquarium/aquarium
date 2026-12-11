import { describe, expect, it, vi } from "vitest";

import { ChunkedUploadError, uploadInChunks } from "@/lib/uploads/chunked-client";

function reply(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

describe("uploadInChunks", () => {
  it("sends slices with the upload headers, then finalizes", async () => {
    const calls: Record<string, string>[] = [];
    const fetchImpl = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
      const h = init?.headers as Record<string, string>;
      calls.push(h);
      const offset = Number(h["x-import-offset"]);
      const size = init?.body ? (init.body as Blob).size : 0;
      return offset + size < 10 || size ? reply(200, { received: offset + size }) : reply(200, { path: "p" });
    });
    const data = await uploadInChunks({
      url: "/api/chat/upload",
      file: new Blob([new Uint8Array(10)]),
      headers: { "x-upload-approval": "ua_1" },
      chunkSize: 4,
      uploadId: "up-1",
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });
    expect(data).toEqual({ path: "p" });
    expect(calls.map((h) => h["x-import-offset"])).toEqual(["0", "4", "8", "10"]);
    expect(calls.every((h) => h["x-import-id"] === "up-1" && h["x-upload-approval"] === "ua_1")).toBe(true);
  });

  it("does not retry a refusal (403 approval) and surfaces its detail", async () => {
    const fetchImpl = vi.fn(async () => reply(403, { error: "approval_invalid", detail: "Not approved." }));
    const run = uploadInChunks({
      url: "/x",
      file: new Blob([new Uint8Array(3)]),
      headers: {},
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });
    await expect(run).rejects.toBeInstanceOf(ChunkedUploadError);
    await expect(run).rejects.toThrow("Not approved.");
    expect(fetchImpl).toHaveBeenCalledTimes(1);
  });
});
