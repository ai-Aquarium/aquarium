/**
 * Chunked upload spool for the BFF upload routes (`/api/files/import`,
 * `/api/chat/upload`, `/api/projects/:slug/files/upload`).
 *
 * Large files arrive as a sequence of short chunk requests
 * (`x-import-id`/`x-import-offset`/`x-import-total`) appended to a
 * per-principal `.part` file; a final request at offset == total streams the
 * assembled file to the route's `finalize`. Browsers kill any single request
 * that runs long enough (observed: Safari aborts a ~1 GiB POST at ~300 s on
 * every network), so no individual request may carry a whole large file, and
 * nothing is buffered in memory. Abandoned spools are swept after
 * SPOOL_TTL_MS.
 *
 * Each request with offset < total appends its body and returns
 * `{received}` — the authoritative byte count, so a lost response or retry
 * just resyncs (a request whose offset doesn't match `received` gets 409 +
 * `{received}`). Finalize is idempotent: its answer is cached in a `.done`
 * marker so a retried finalize can never store or register twice.
 */
import { createReadStream, createWriteStream } from "node:fs";
import {
  mkdir,
  readdir,
  readFile,
  rm,
  stat,
  statfs,
  writeFile,
} from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { Readable, Transform } from "node:stream";
import { pipeline } from "node:stream/promises";
import { NextResponse } from "next/server";

import { slug } from "@/lib/supabase/storage";
import type { Principal } from "@/types";

const SPOOL_TTL_MS = 24 * 60 * 60 * 1000;

/** Lazy so tests can redirect via TMPDIR before a request is handled. */
function spoolRoot(): string {
  return join(tmpdir(), "agent-home-imports");
}

function spoolPathFor(principal: Principal, uploadId: string): string {
  return join(spoolRoot(), slug(principal.user_id), `${slug(uploadId)}.part`);
}

/** Best-effort sweep of abandoned spool/done files older than the TTL. */
async function sweepSpool(): Promise<void> {
  let dirs: string[];
  try {
    dirs = await readdir(spoolRoot());
  } catch {
    return;
  }
  const now = Date.now();
  for (const dir of dirs) {
    const dirPath = join(spoolRoot(), dir);
    let entries: string[];
    try {
      entries = await readdir(dirPath);
    } catch {
      continue;
    }
    for (const entry of entries) {
      const p = join(dirPath, entry);
      try {
        const s = await stat(p);
        if (now - s.mtimeMs > SPOOL_TTL_MS) await rm(p, { force: true });
      } catch {
        // Gone or unreadable — leave it for the next sweep.
      }
    }
  }
}

async function spoolSize(path: string): Promise<number> {
  try {
    return (await stat(path)).size;
  } catch {
    return 0;
  }
}

/** Spools with a request writing or finalizing right now (one at a time). */
const activeSpools = new Set<string>();

class ChunkOverflow extends Error {}

/** Passes at most `max` bytes, then fails, so nothing past the declared size reaches disk. */
function byteLimit(max: number): Transform {
  let seen = 0;
  return new Transform({
    transform(chunk: Buffer, _enc, cb) {
      seen += chunk.length;
      if (seen > max)
        cb(new ChunkOverflow("Chunk exceeds the declared total size."));
      else cb(null, chunk);
    },
  });
}

/** A web stream that errors unless exactly `max` bytes pass. */
export function limitStream(
  body: ReadableStream<Uint8Array>,
  max: number,
): ReadableStream<Uint8Array> {
  let seen = 0;
  return body.pipeThrough(
    new TransformStream<Uint8Array, Uint8Array>({
      transform(chunk, controller) {
        seen += chunk.byteLength;
        if (seen > max)
          controller.error(
            new Error("The body is larger than its Content-Length."),
          );
        else controller.enqueue(chunk);
      },
      flush(controller) {
        if (seen < max)
          controller.error(
            new Error("The body is smaller than its declared size."),
          );
      },
    }),
  );
}

function markerPaths(spool: string) {
  return {
    done: spool.replace(/\.part$/, ".done"),
    cancel: spool.replace(/\.part$/, ".cancel"),
  };
}

async function exists(path: string): Promise<boolean> {
  try {
    await stat(path);
    return true;
  } catch {
    return false;
  }
}

/**
 * Cancel a chunked upload: later chunks get 410, staged bytes go, and a
 * stored result (now, or when a running finalize finishes) is handed to
 * `discard`. The marker is written before the result is checked, and
 * finalize writes its result before checking the marker, so one of the two
 * always sees the other.
 */
export async function cancelChunkedUpload(
  principal: Principal,
  uploadId: string,
  discard: (payload: unknown) => Promise<void>,
): Promise<NextResponse> {
  const spool = spoolPathFor(principal, uploadId);
  const { done, cancel } = markerPaths(spool);
  await mkdir(dirname(spool), { recursive: true });
  await writeFile(cancel, "");
  await rm(spool, { force: true });
  try {
    const payload = JSON.parse(await readFile(done, "utf8"));
    await discard(payload);
    await rm(done, { force: true });
  } catch {
    // Nothing stored (yet).
  }
  return NextResponse.json({ cancelled: true });
}

export function chunkError(
  detail: string,
  status: number,
  error = "import_failed",
) {
  return NextResponse.json({ error, detail }, { status });
}

export interface ChunkInfo {
  uploadId: string;
  offset: number;
  total: number;
}

/** Whether the request is one chunk of a chunked upload. */
export function isChunked(request: Request): boolean {
  return Boolean(request.headers.get("x-import-id"));
}

/** The chunk headers, or a 400 when they are malformed. */
export function readChunkInfo(request: Request): ChunkInfo | NextResponse {
  const uploadId = request.headers.get("x-import-id") ?? "";
  const offset = Number(request.headers.get("x-import-offset"));
  const total = Number(request.headers.get("x-import-total"));
  if (
    !uploadId ||
    !Number.isSafeInteger(offset) ||
    !Number.isSafeInteger(total) ||
    offset < 0 ||
    total <= 0
  ) {
    return chunkError("Invalid chunk headers.", 400, "bad_chunk_headers");
  }
  return { uploadId, offset, total };
}

export interface ChunkHandlers {
  /** Checked on every chunk (limits, approval, space); a response refuses it. */
  admit: (chunk: ChunkInfo) => Promise<NextResponse | null>;
  /** Store the assembled file; a 2xx JSON answer is cached for retries. */
  finalize: (
    body: ReadableStream<Uint8Array>,
    total: number,
  ) => Promise<NextResponse>;
  /** Undo a stored result when the upload was cancelled meanwhile. */
  discard?: (payload: unknown) => Promise<void>;
  /** Log prefix (`import`, `chat-upload`, …). */
  label?: string;
}

/** Handle one chunk request (append, resync or finalize). */
export async function handleChunk(
  request: Request,
  principal: Principal,
  chunk: ChunkInfo,
  { admit, finalize, discard, label = "import" }: ChunkHandlers,
): Promise<NextResponse> {
  const { uploadId, offset, total } = chunk;
  const refused = await admit(chunk);
  if (refused) return refused;

  await sweepSpool();
  const spool = spoolPathFor(principal, uploadId);
  const { done: donePath, cancel: cancelPath } = markerPaths(spool);
  if (await exists(cancelPath)) {
    return chunkError("This upload was cancelled.", 410, "cancelled");
  }

  // Idempotent finalize: a retry after a lost response returns the cached
  // result instead of re-uploading and double-registering.
  if (offset === total) {
    try {
      const cached = JSON.parse(await readFile(donePath, "utf8"));
      return NextResponse.json(cached);
    } catch {
      // No marker — fall through to a real finalize (or resync below).
    }
  }

  await mkdir(dirname(spool), { recursive: true });
  if (activeSpools.has(spool)) {
    return NextResponse.json(
      { error: "offset_mismatch", received: await spoolSize(spool) },
      { status: 409 },
    );
  }
  activeSpools.add(spool);
  try {
    return await appendOrFinalize();
  } finally {
    activeSpools.delete(spool);
  }

  async function appendOrFinalize(): Promise<NextResponse> {
    const received = await spoolSize(spool);
    if (offset !== received) {
      return NextResponse.json(
        { error: "offset_mismatch", received },
        { status: 409 },
      );
    }

    if (offset < total) {
      if (!request.body) {
        return chunkError("A request body is required.", 400, "missing_file");
      }
      if (offset === 0) {
        // Fresh upload — refuse early if the spool disk can't hold the file.
        try {
          const fs2 = await statfs(spoolRoot());
          if (fs2.bavail * fs2.bsize < total) {
            return chunkError(
              "Not enough free space to stage this import.",
              507,
            );
          }
        } catch {
          // statfs unavailable/failed — proceed and let writes surface ENOSPC.
        }
      }
      const t0 = Date.now();
      try {
        await pipeline(
          Readable.fromWeb(
            request.body as unknown as import("node:stream/web").ReadableStream,
          ),
          byteLimit(total - offset),
          createWriteStream(spool, { flags: "a" }),
        );
      } catch (err) {
        if (err instanceof ChunkOverflow) {
          await rm(spool, { force: true });
          return chunkError(err.message, 400, "chunk_overflow");
        }
        return chunkError(
          err instanceof Error ? err.message : "Chunk write failed.",
          502,
          "chunk_write_failed",
        );
      }
      if (await exists(cancelPath)) {
        // Cancelled while this chunk was being written: don't keep it.
        await rm(spool, { force: true });
        return chunkError("This upload was cancelled.", 410, "cancelled");
      }
      const now = await spoolSize(spool);
      if (now > total) {
        await rm(spool, { force: true });
        return chunkError(
          "Chunk exceeds the declared total size.",
          400,
          "chunk_overflow",
        );
      }
      console.info(
        `${label}-chunk user=${principal.user_id} id=${uploadId.slice(0, 8)} received=${now} total=${total} ms=${Date.now() - t0}`,
      );
      return NextResponse.json({ received: now });
    }

    // offset === received === total → finalize
    const t0 = Date.now();
    try {
      // Exactly the declared (approved) bytes, even if the file changed since.
      const res = await finalize(
        Readable.toWeb(
          createReadStream(spool, { start: 0, end: total - 1 }),
        ) as unknown as ReadableStream<Uint8Array>,
        total,
      );
      if (res.status >= 200 && res.status < 300) {
        const payload = await res
          .clone()
          .json()
          .catch(() => null);
        if (payload) await writeFile(donePath, JSON.stringify(payload));
        await rm(spool, { force: true });
        if (await exists(cancelPath)) {
          if (payload && discard) await discard(payload);
          await rm(donePath, { force: true });
          return chunkError("This upload was cancelled.", 410, "cancelled");
        }
      }
      console.info(
        `${label}-finalize user=${principal.user_id} id=${uploadId.slice(0, 8)} bytes=${total} status=${res.status} ms=${Date.now() - t0}`,
      );
      return res;
    } catch (err) {
      return chunkError(
        err instanceof Error ? err.message : "Import failed.",
        502,
      );
    }
  }
}
