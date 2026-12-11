/**
 * POST /api/uploads/approvals — ask an owner or admin to approve one upload
 * operation: `{surface: "chat"|"project"|"import", target, files: [{name, size}]}`
 * (only the files over the no-approval limit). Answers the request
 * `{id, status, files, total_bytes}`; an owner's or admin's own request is
 * `approved` at once. Python (`hermes_cli/upload_approvals.py`) validates.
 */
import { NextResponse } from "next/server";

import { getPrincipal } from "@/lib/auth/principal";
import { uploadPolicy } from "@/lib/chat/upload-space";

import { NO_STORE, proxy } from "./proxy";

const SURFACES = new Set(["chat", "project", "import"]);

export async function POST(request: Request): Promise<NextResponse> {
  if (!(await getPrincipal())) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401, headers: NO_STORE });
  }
  let body: { surface?: unknown; target?: unknown; files?: unknown };
  try {
    body = (await request.json()) as typeof body;
  } catch {
    return NextResponse.json({ error: "bad_json" }, { status: 400, headers: NO_STORE });
  }
  const files = Array.isArray(body?.files) ? body.files : null;
  if (typeof body?.surface !== "string" || !SURFACES.has(body.surface) || !files || files.length === 0) {
    return NextResponse.json(
      { error: "bad_body", detail: "Send {surface, target, files: [{name, size}]}." },
      { status: 400, headers: NO_STORE },
    );
  }
  return proxy("/api/upload-approvals", {
    method: "POST",
    json: {
      surface: body.surface,
      target: typeof body.target === "string" ? body.target : null,
      files: files.map((f) => ({
        name: (f as { name?: unknown })?.name,
        size: (f as { size?: unknown })?.size,
      })),
      // This box's effective limit (may be a lower legacy env override).
      no_approval_max_bytes: (await uploadPolicy()).maxBytes,
    },
  });
}
