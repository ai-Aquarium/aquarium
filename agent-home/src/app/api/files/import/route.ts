/**
 * POST /api/files/import — Folder Bridge import (byte-faithful copy of one
 * local file into the file store).
 *
 * The browser posts the raw `File` as the request body (not multipart) with
 * metadata in headers (`x-file-name`, `x-source-path`, `x-folder-label`).
 * The BFF streams the body through a SHA-256 TransformStream straight to
 * principal-scoped Storage with `duplex: 'half'` — zero buffering, works for
 * any file size — then registers the asset in `file_assets` (surface
 * `agent_home`). The response carries the server-computed SHA-256.
 *
 * Bytes never traverse the app-mcp WebSocket or the model context: the agent
 * only ever sees the registry row.
 *
 * Files over the no-approval limit (Settings → Uploads) need an approved
 * upload operation named in `x-upload-approval` (`lib/uploads/approval.ts`);
 * nothing over the hard limit is accepted.
 */
import { createHash } from "node:crypto";
import { NextResponse } from "next/server";

import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";
import { uploadPolicy } from "@/lib/chat/upload-space";
import { mediaBucket } from "@/lib/env";
import { guardBodyRoute } from "@/lib/http/body-route-guard";
import { storageAvailable, uploadChatMediaStream } from "@/lib/supabase/storage";
import { admitUpload } from "@/lib/uploads/approval";
import { chunkError, handleChunk, limitStream, readChunkInfo } from "@/lib/uploads/chunked-spool";
import type { Principal } from "@/types";

/** Storage "session" segment for bridge imports (`<user>/folder-bridge/<uuid>-<name>`). */
export const IMPORT_SCOPE = "folder-bridge";

interface ImportMeta {
  fileName: string;
  contentType: string;
  sourcePath: string;
  folderLabel: string;
}

function metaFromHeaders(request: Request): ImportMeta {
  return {
    fileName:
      request.headers.get("x-file-name") != null
        ? decodeURIComponent(request.headers.get("x-file-name")!)
        : "import",
    contentType:
      request.headers.get("content-type") || "application/octet-stream",
    sourcePath: decodeURIComponent(request.headers.get("x-source-path") ?? ""),
    folderLabel: decodeURIComponent(request.headers.get("x-folder-label") ?? ""),
  };
}

const importError = chunkError;

/** Stream `body` through a SHA-256 hash into Storage, then register the asset. */
async function storeAndRegister(
  principal: Principal,
  meta: ImportMeta,
  body: ReadableStream<Uint8Array>,
): Promise<NextResponse> {
  const hasher = createHash("sha256");
  let bytesSeen = 0;
  const hashTransform = new TransformStream<Uint8Array, Uint8Array>({
    transform(chunk, controller) {
      hasher.update(chunk);
      bytesSeen += chunk.length;
      controller.enqueue(chunk);
    },
  });
  const t0 = Date.now();
  const stored = await uploadChatMediaStream(principal, IMPORT_SCOPE, {
    name: meta.fileName,
    contentType: meta.contentType,
    body: body.pipeThrough(hashTransform),
  });
  const storageMs = Date.now() - t0;
  const sha256 = hasher.digest("hex");
  const client = await apiClientForRequest();
  const asset = await client.registerFile({
    filename: stored.name,
    content_type: stored.content_type,
    byte_size: bytesSeen,
    sha256,
    storage_bucket: mediaBucket(),
    storage_path: stored.path,
    conversation:
      meta.folderLabel && meta.sourcePath
        ? `${meta.folderLabel}/${meta.sourcePath}`
        : undefined,
  });
  console.info(
    `import-store user=${principal.user_id} name=${meta.fileName} bytes=${bytesSeen} storage_ms=${storageMs}`,
  );
  return NextResponse.json({
    asset,
    sha256,
    size: bytesSeen,
    storage_bucket: mediaBucket(),
    storage_path: stored.path,
  });
}

/**
 * Chunked path (`lib/uploads/chunked-spool.ts`). Every chunk re-checks the
 * hard limit and — over the no-approval limit — the operation's approval
 * (spent once, keyed by the import id, so later chunks pass free).
 */
async function handleChunkedImport(
  request: Request,
  principal: Principal,
  meta: ImportMeta,
): Promise<NextResponse> {
  const chunk = readChunkInfo(request);
  if (chunk instanceof NextResponse) return chunk;
  const policy = await uploadPolicy();
  return handleChunk(request, principal, chunk, {
    admit: ({ uploadId, offset, total }) =>
      admitUpload(
        request,
        policy,
        { name: meta.fileName, size: total, key: uploadId, surface: "import", target: meta.folderLabel || null },
        { space: offset === 0 },
      ),
    finalize: (body) => storeAndRegister(principal, meta, body),
  });
}

export async function POST(request: Request): Promise<NextResponse> {
  // Not matched by the middleware (`lib/http/body-route-guard.ts`).
  const denied = await guardBodyRoute(request);
  if (denied) return denied;
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  if (!storageAvailable()) {
    return NextResponse.json(
      {
        error: "storage_unconfigured",
        detail: "Media storage is not configured.",
      },
      { status: 501 },
    );
  }

  const meta = metaFromHeaders(request);
  if (request.headers.get("x-import-id")) {
    return handleChunkedImport(request, principal, meta);
  }

  // Browsers drop Content-Length on a streaming body, so the client also
  // declares the size in `x-file-size`.
  const contentLength = Number(
    request.headers.get("content-length") ?? request.headers.get("x-file-size") ?? "0",
  );
  if (!request.body) {
    return NextResponse.json(
      { error: "missing_file", detail: "A request body is required." },
      { status: 400 },
    );
  }
  // Limits and approval are checked against the declared size, so it must be
  // declared, and the body may not run past it.
  if (!Number.isSafeInteger(contentLength) || contentLength <= 0) {
    return NextResponse.json(
      { error: "length_required", detail: "Send Content-Length or x-file-size, or upload in chunks." },
      { status: 411 },
    );
  }

  const policy = await uploadPolicy();
  const refused = await admitUpload(request, policy, {
    name: meta.fileName,
    size: contentLength,
    surface: "import",
    target: meta.folderLabel || null,
  });
  if (refused) return refused;

  const t0 = Date.now();
  try {
    return await storeAndRegister(principal, meta, limitStream(request.body, contentLength));
  } catch (err) {
    return importError(
      err instanceof Error ? err.message : "Import failed.",
      502,
    );
  } finally {
    console.info(
      `import-request user=${principal.user_id} name=${meta.fileName} content_length=${contentLength} ms=${Date.now() - t0}`,
    );
  }
}
