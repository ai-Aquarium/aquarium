/**
 * Chunked upload from the browser (client-safe).
 *
 * Browsers abort any single request that runs long enough (Safari kills a
 * ~1 GiB POST at ~300 s on every network tried), so a big file goes up in
 * sequential slices the BFF appends to a spool file
 * (`lib/uploads/chunked-spool.ts`); a final empty request at offset == total
 * makes it store the assembled file. Every request is short, every
 * `{received}` response is the server's authoritative byte count (lost
 * responses resync via 409 instead of re-sending), and each chunk retries
 * with backoff on network/server errors — so a killed connection costs one
 * chunk, not the upload. A 4xx other than 409 is final (no retry).
 */

export const DEFAULT_CHUNK_SIZE = 16 * 1024 * 1024;
export const CHUNK_MAX_ATTEMPTS = 4;

export interface ChunkedResponse {
  received?: number;
  error?: string;
  detail?: string;
  [key: string]: unknown;
}

export class ChunkedUploadError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly body: ChunkedResponse,
  ) {
    super(message);
    this.name = "ChunkedUploadError";
  }
}

export interface ChunkedUploadOptions {
  url: string;
  file: Blob;
  /** Metadata headers sent with every chunk (`x-file-name`, …). */
  headers: Record<string, string>;
  chunkSize?: number;
  onProgress?: (sent: number, total: number) => void;
  signal?: AbortSignal;
  fetchImpl?: typeof fetch;
  uploadId?: string;
  /** Wording for errors ("Import failed", "Upload failed"). */
  failure?: string;
}

export function newUploadId(): string {
  return typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

async function readBody(res: Response): Promise<ChunkedResponse> {
  try {
    return (await res.json()) as ChunkedResponse;
  } catch {
    // Non-JSON error page; the status code carries the failure.
    return {};
  }
}

function aborted(signal?: AbortSignal): boolean {
  return signal?.aborted === true;
}

function final(err: unknown): boolean {
  return err instanceof ChunkedUploadError && err.status >= 400 && err.status < 500;
}

/** Upload `file` in slices; resolves with the server's final answer. */
export async function uploadInChunks(opts: ChunkedUploadOptions): Promise<ChunkedResponse> {
  const {
    url,
    file,
    headers,
    chunkSize = DEFAULT_CHUNK_SIZE,
    onProgress,
    signal,
    fetchImpl = fetch,
    uploadId = newUploadId(),
    failure = "Upload failed",
  } = opts;
  const total = file.size;

  const post = async (offset: number, body: Blob | null) => {
    const res = await fetchImpl(url, {
      method: "POST",
      ...(body ? { body } : {}),
      ...(signal ? { signal } : {}),
      headers: {
        ...headers,
        "x-import-id": uploadId,
        "x-import-offset": String(offset),
        "x-import-total": String(total),
      },
    });
    return { res, data: await readBody(res) };
  };
  const fail = (res: Response, data: ChunkedResponse) =>
    new ChunkedUploadError(
      data.detail || data.error || `${failure} (HTTP ${res.status}).`,
      res.status,
      data,
    );

  let offset = 0;
  while (offset < total) {
    const end = Math.min(offset + chunkSize, total);
    for (let attempt = 0; ; attempt++) {
      try {
        const { res, data } = await post(offset, file.slice(offset, end));
        if (res.status === 409 && typeof data.received === "number") {
          offset = data.received; // resync to the server's byte count
          break;
        }
        if (!res.ok) throw fail(res, data);
        offset = typeof data.received === "number" ? data.received : end;
        break;
      } catch (err) {
        if (aborted(signal) || final(err) || attempt + 1 >= CHUNK_MAX_ATTEMPTS) throw err;
        await sleep(500 * 2 ** attempt);
      }
    }
    onProgress?.(Math.min(offset, total), total);
  }

  // Finalize: empty request at offset == total. Idempotent server-side, so
  // it can be retried like any chunk.
  for (let attempt = 0; ; attempt++) {
    try {
      const { res, data } = await post(total, null);
      if (res.status === 409 && typeof data.received === "number") {
        if (data.received >= total) continue;
        throw new ChunkedUploadError(
          `${failure}: the server only received ${data.received} of ${total} bytes.`,
          409,
          data,
        );
      }
      if (!res.ok) throw fail(res, data);
      onProgress?.(total, total);
      return data;
    } catch (err) {
      if (aborted(signal) || final(err) || attempt + 1 >= CHUNK_MAX_ATTEMPTS) throw err;
      await sleep(500 * 2 ** attempt);
    }
  }
}
