/**
 * Upload approvals at the BFF upload routes (Settings → Uploads).
 *
 * Files up to the no-approval limit (default 1 GB) upload as before. A bigger
 * file, up to the hard limit (default 5 GB), must name an approval in the
 * `x-upload-approval` header: one approval covers one upload operation (the
 * big files sent together), an owner or admin grants it in Needs you, and
 * the route spends it for this file through the Python registry
 * (`hermes_cli/upload_approvals.py`) before storing any byte. Anything over
 * the hard limit is refused with 413.
 */
import { NextResponse } from "next/server";

import { HermesApiError } from "@/lib/api/client";
import { apiClientForRequest } from "@/lib/auth/principal";
import { formatUploadLimit } from "@/lib/chat/upload-limit";
import { tooLarge, uploadRefusal, type UploadPolicy } from "@/lib/chat/upload-space";

export const APPROVAL_HEADER = "x-upload-approval";

const APPROVAL_ID_RE = /^ua_[A-Za-z0-9]{1,64}$/;

export function approvalRequiredDetail(policy: UploadPolicy): string {
  return `Files over ${formatUploadLimit(policy.maxBytes)} need an owner or admin to approve the upload.`;
}

function approvalId(request: Request): string | null {
  const raw = request.headers.get(APPROVAL_HEADER)?.trim() ?? "";
  return APPROVAL_ID_RE.test(raw) ? raw : null;
}

/**
 * 413 over the hard limit, 403 `approval_required` over the no-approval limit
 * without an approval header; null otherwise. Spends nothing, so routes can
 * call it before reading the body.
 */
export function approvalGate(
  request: Request,
  size: number,
  policy: UploadPolicy,
): NextResponse | null {
  if (!Number.isFinite(size) || size <= policy.maxBytes) return null;
  if (size > policy.approvedMaxBytes) return tooLarge(policy.approvedMaxBytes);
  if (approvalId(request)) return null;
  return NextResponse.json(
    { error: "approval_required", detail: approvalRequiredDetail(policy) },
    { status: 403 },
  );
}

export interface AdmitFile {
  name: string;
  size: number;
  /** Where the file goes: an approval only covers the destination it was granted for. */
  surface: "chat" | "project" | "import";
  target: string | null;
  /** The upload's own id (chunked uploads): a retry spends the approval again for free. */
  key?: string;
}

/**
 * Admit one file: limits (413 / 403), free space (507, unless `space` is
 * false) and — over the no-approval limit — spend its approval. Null when the
 * upload may go ahead.
 */
export async function admitUpload(
  request: Request,
  policy: UploadPolicy,
  file: AdmitFile,
  { space = true }: { space?: boolean } = {},
): Promise<NextResponse | null> {
  const gated = approvalGate(request, file.size, policy);
  if (gated) return gated;
  if (space) {
    const noSpace = uploadRefusal(file.size, { ...policy, maxBytes: Number.POSITIVE_INFINITY });
    if (noSpace) return noSpace;
  }
  if (file.size <= policy.maxBytes) return null;
  const id = approvalId(request)!;
  try {
    const client = await apiClientForRequest();
    await client.request(`/api/upload-approvals/${encodeURIComponent(id)}/consume`, {
      method: "POST",
      json: {
        name: file.name,
        size: file.size,
        surface: file.surface,
        target: file.target || null,
        key: file.key ?? null,
      },
    });
    return null;
  } catch (err) {
    if (err instanceof HermesApiError && (err.status === 403 || err.status === 404)) {
      return NextResponse.json(
        {
          error: "approval_invalid",
          detail:
            "This upload is not approved, or its approval was already used or has expired. Ask for approval again.",
        },
        { status: 403 },
      );
    }
    return NextResponse.json(
      { error: "approval_unavailable", detail: "Could not check the upload approval. Try again." },
      { status: 503 },
    );
  }
}
