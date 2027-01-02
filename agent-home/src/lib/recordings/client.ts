"use client";

/**
 * Browser-side client for the `/api/recordings*` BFF routes — the only way the
 * RecordWidget and the `/recordings` pages talk to the pipeline. Same-origin
 * fetch only; the Python API stays behind the BFF (see `lib/api/client.ts`).
 */
import type {
  RecordingDetail,
  RecordingFinalizeInput,
  RecordingFinalizeResponse,
  RecordingImportResponse,
  RecordingPatch,
  RecordingSegmentsResponse,
  RecordingsListResponse,
  RecordingStartInput,
  RecordingStartResponse,
  RecordingsQuery,
} from "@/lib/recordings/types";

export class RecordingsApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = "RecordingsApiError";
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, { ...init, cache: "no-store" });
  } catch {
    throw new RecordingsApiError(0, "Couldn't reach Aquarium. Try again.");
  }
  if (!res.ok) {
    const parsed = (await res.json().catch(() => null)) as { detail?: string } | null;
    throw new RecordingsApiError(res.status, parsed?.detail ?? "That didn't go through.");
  }
  return (await res.json()) as T;
}

export function recordingsQueryString(query: RecordingsQuery): string {
  const params = new URLSearchParams();
  if (query.from) params.set("from", query.from);
  if (query.to) params.set("to", query.to);
  if (query.lang) params.set("lang", query.lang);
  if (query.source) params.set("source", query.source);
  if (query.q) params.set("q", query.q);
  if (query.starred) params.set("starred", "1");
  if (query.limit != null) params.set("limit", String(query.limit));
  if (query.offset != null) params.set("offset", String(query.offset));
  const qs = params.toString();
  return qs ? `?${qs}` : "";
}

export function listRecordings(query: RecordingsQuery = {}): Promise<RecordingsListResponse> {
  return request(`/api/recordings${recordingsQueryString(query)}`);
}

export function startRecording(input: RecordingStartInput): Promise<RecordingStartResponse> {
  return request("/api/recordings", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(input),
  });
}

/**
 * Append one audio chunk (~5 s) to a live session — the contract's
 * `multipart/form-data` form with the `audio` field, so the bytes cross the
 * wire once rather than as base64. `client_t0_s` is the chunk's offset in the
 * capture so the backend can place it even without container timestamps.
 */
export function postRecordingSegment(
  id: string,
  audio: Blob,
  clientT0S?: number,
): Promise<RecordingSegmentsResponse> {
  const form = new FormData();
  const ext = (audio.type.split("/")[1] ?? "bin").split(";")[0] || "bin";
  form.append("audio", audio, `chunk.${ext}`);
  if (clientT0S != null) form.append("client_t0_s", String(clientT0S));
  return request(`/api/recordings/${encodeURIComponent(id)}/segments`, {
    method: "POST",
    body: form,
  });
}

export function finalizeRecording(
  id: string,
  input: RecordingFinalizeInput = {},
): Promise<RecordingFinalizeResponse> {
  return request(`/api/recordings/${encodeURIComponent(id)}/finalize`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(input),
  });
}

export async function abortRecording(id: string): Promise<void> {
  let res: Response;
  try {
    res = await fetch(`/api/recordings/${encodeURIComponent(id)}/abort`, {
      method: "POST",
      cache: "no-store",
    });
  } catch {
    throw new RecordingsApiError(0, "Couldn't reach Aquarium. Try again.");
  }
  if (!res.ok) {
    const parsed = (await res.json().catch(() => null)) as { detail?: string } | null;
    throw new RecordingsApiError(res.status, parsed?.detail ?? "That didn't go through.");
  }
}

export function getRecording(id: string): Promise<RecordingDetail> {
  return request(`/api/recordings/${encodeURIComponent(id)}`);
}

export function patchRecording(id: string, patch: RecordingPatch): Promise<RecordingDetail> {
  return request(`/api/recordings/${encodeURIComponent(id)}`, {
    method: "PATCH",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(patch),
  });
}

export async function deleteRecording(id: string): Promise<void> {
  let res: Response;
  try {
    res = await fetch(`/api/recordings/${encodeURIComponent(id)}`, {
      method: "DELETE",
      cache: "no-store",
    });
  } catch {
    throw new RecordingsApiError(0, "Couldn't reach Aquarium. Try again.");
  }
  if (!res.ok) {
    const parsed = (await res.json().catch(() => null)) as { detail?: string } | null;
    throw new RecordingsApiError(res.status, parsed?.detail ?? "That didn't go through.");
  }
}

export function importRecording(file: File | Blob): Promise<RecordingImportResponse> {
  const form = new FormData();
  const name = file instanceof File ? file.name : "import";
  form.append("file", file, name);
  return request("/api/recordings/import", { method: "POST", body: form });
}
