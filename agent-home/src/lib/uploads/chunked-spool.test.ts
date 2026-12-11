/**
 * The shared chunk spool: no byte past the declared size reaches disk,
 * finalize stores exactly the declared bytes, and a cancelled upload keeps
 * nothing (between chunks, or when its finalize finishes after the cancel).
 */
import { mkdtemp, readdir, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { NextResponse } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { cancelChunkedUpload, handleChunk, type ChunkHandlers } from "@/lib/uploads/chunked-spool";
import type { Principal } from "@/types";

vi.mock("@/lib/supabase/storage", () => ({
  slug: (input: string) => input.replace(/[^A-Za-z0-9._-]+/g, "_") || "file",
}));

const mia: Principal = { user_id: "mia", display: "Mia", role: "member", channels: [], is_owner: false };

let root: string;
beforeEach(async () => {
  root = await mkdtemp(join(tmpdir(), "spool-test-"));
  vi.stubEnv("TMPDIR", root);
});
afterEach(async () => {
  vi.unstubAllEnvs();
  await rm(root, { recursive: true, force: true });
});

function req(bytes: Uint8Array | null): Request {
  return new Request("http://home.test/x", { method: "POST", ...(bytes ? { body: bytes as BodyInit } : {}) });
}

async function readAll(body: ReadableStream<Uint8Array>): Promise<number> {
  let n = 0;
  const reader = body.getReader();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return n;
    n += value.byteLength;
  }
}

function handlers(over: Partial<ChunkHandlers> = {}): ChunkHandlers {
  return {
    admit: async () => null,
    finalize: async (body) => NextResponse.json({ path: "mia/s1/a.bin", bytes: await readAll(body) }),
    ...over,
  };
}

const spoolFiles = async () => readdir(join(root, "agent-home-imports", "mia")).catch(() => [] as string[]);

describe("handleChunk", () => {
  it("refuses a chunk that runs past the declared total and keeps none of it", async () => {
    const res = await handleChunk(req(new Uint8Array(20)), mia, { uploadId: "u1", offset: 0, total: 10 }, handlers());
    expect(res.status).toBe(400);
    expect(((await res.json()) as { error: string }).error).toBe("chunk_overflow");
    expect((await spoolFiles()).filter((f) => f.endsWith(".part"))).toEqual([]);
  });

  it("finalizes with exactly the declared bytes", async () => {
    const chunk = (offset: number, b: Uint8Array | null) =>
      handleChunk(req(b), mia, { uploadId: "u2", offset, total: 10 }, handlers());
    expect(await (await chunk(0, new Uint8Array(6))).json()).toEqual({ received: 6 });
    expect(await (await chunk(6, new Uint8Array(4))).json()).toEqual({ received: 10 });
    expect(await (await chunk(10, null)).json()).toEqual({ path: "mia/s1/a.bin", bytes: 10 });
  });

  it("a cancel between chunks drops the staged bytes and refuses the rest", async () => {
    const h = handlers();
    await handleChunk(req(new Uint8Array(6)), mia, { uploadId: "u3", offset: 0, total: 10 }, h);
    const discard = vi.fn(async () => {});
    await cancelChunkedUpload(mia, "u3", discard);
    expect((await spoolFiles()).filter((f) => f.endsWith(".part"))).toEqual([]);
    const next = await handleChunk(req(new Uint8Array(4)), mia, { uploadId: "u3", offset: 6, total: 10 }, h);
    expect(next.status).toBe(410);
    expect(discard).not.toHaveBeenCalled();
  });

  it("a cancel while a chunk is being written keeps none of it", async () => {
    const body = new ReadableStream<Uint8Array>({
      async pull(controller) {
        await cancelChunkedUpload(mia, "u6", async () => {});
        controller.enqueue(new Uint8Array(4));
        controller.close();
      },
    });
    const res = await handleChunk(
      new Request("http://home.test/x", { method: "POST", body, duplex: "half" } as RequestInit),
      mia,
      { uploadId: "u6", offset: 0, total: 10 },
      handlers(),
    );
    expect(res.status).toBe(410);
    expect((await spoolFiles()).filter((f) => f.endsWith(".part"))).toEqual([]);
  });

  it("a cancel during finalize discards what finalize stored", async () => {
    const discard = vi.fn(async () => {});
    const h = handlers({
      discard,
      finalize: async (body) => {
        await readAll(body);
        await cancelChunkedUpload(mia, "u4", async () => {});
        return NextResponse.json({ path: "mia/s1/late.bin" });
      },
    });
    await handleChunk(req(new Uint8Array(3)), mia, { uploadId: "u4", offset: 0, total: 3 }, h);
    const res = await handleChunk(req(null), mia, { uploadId: "u4", offset: 3, total: 3 }, h);
    expect(res.status).toBe(410);
    expect(discard).toHaveBeenCalledWith({ path: "mia/s1/late.bin" });
    expect((await spoolFiles()).filter((f) => f.endsWith(".done"))).toEqual([]);
  });

  it("a cancel after the upload finished discards the stored result", async () => {
    const h = handlers();
    await handleChunk(req(new Uint8Array(3)), mia, { uploadId: "u5", offset: 0, total: 3 }, h);
    await handleChunk(req(null), mia, { uploadId: "u5", offset: 3, total: 3 }, h);
    const discard = vi.fn(async () => {});
    await cancelChunkedUpload(mia, "u5", discard);
    expect(discard).toHaveBeenCalledWith({ path: "mia/s1/a.bin", bytes: 3 });
  });
});
