/**
 * Asking for upload approval from the browser (client-safe).
 *
 * Files over the no-approval limit (Settings → Uploads, default 1 GB) go up
 * only once an owner or admin approves them. One request covers one upload
 * operation — the big files picked together — and the upload waits here
 * until it is answered. An owner's or admin's own request comes back
 * approved at once.
 */
import type { ChunkedUploadOptions } from "@/lib/uploads/chunked-client";

export type UploadApprovalStatus = "pending" | "approved" | "denied" | "expired";
export type UploadSurface = "chat" | "project" | "import";

export interface UploadApprovalView {
  id: string;
  status: UploadApprovalStatus;
  files: { name: string; size: number; used: boolean }[];
  total_bytes: number;
}

export const APPROVAL_HEADER = "x-upload-approval";
export const APPROVAL_POLL_MS = 5000;

function detailOf(body: unknown, fallback: string): string {
  if (body && typeof body === "object") {
    const b = body as { detail?: unknown; error?: unknown };
    if (typeof b.detail === "string" && b.detail) return b.detail;
  }
  return fallback;
}

export async function requestUploadApproval(
  surface: UploadSurface,
  target: string | null,
  files: { name: string; size: number }[],
  fetchImpl: typeof fetch = fetch,
): Promise<UploadApprovalView> {
  const res = await fetchImpl("/api/uploads/approvals", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ surface, target, files }),
  });
  const body = (await res.json().catch(() => null)) as UploadApprovalView | null;
  if (!res.ok || !body?.id) {
    throw new Error(detailOf(body, "Could not ask for upload approval."));
  }
  return body;
}

const sleep = (ms: number, signal?: AbortSignal) =>
  new Promise<void>((resolve) => {
    const t = setTimeout(resolve, ms);
    signal?.addEventListener("abort", () => {
      clearTimeout(t);
      resolve();
    });
  });

/** Poll until the request is answered (or `signal` aborts: resolves null). */
export async function waitForUploadApproval(
  approval: UploadApprovalView,
  {
    signal,
    intervalMs = APPROVAL_POLL_MS,
    fetchImpl = fetch,
  }: { signal?: AbortSignal; intervalMs?: number; fetchImpl?: typeof fetch } = {},
): Promise<UploadApprovalView | null> {
  let current = approval;
  while (current.status === "pending") {
    await sleep(intervalMs, signal);
    if (signal?.aborted) return null;
    try {
      const res = await fetchImpl(`/api/uploads/approvals/${encodeURIComponent(current.id)}`);
      if (res.ok) current = (await res.json()) as UploadApprovalView;
    } catch {
      // Offline for a moment — keep waiting.
    }
  }
  return current;
}

export function approvalRefusedMessage(status: UploadApprovalStatus): string {
  return status === "denied"
    ? "An owner or admin declined this upload"
    : "The upload approval expired. Add the file again to ask again";
}

/** Headers that name an approval for a chunked upload. */
export function withApproval(
  headers: ChunkedUploadOptions["headers"],
  approvalId: string | undefined,
): ChunkedUploadOptions["headers"] {
  return approvalId ? { ...headers, [APPROVAL_HEADER]: approvalId } : headers;
}
