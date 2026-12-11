/**
 * /api/uploads/approvals/:id — one upload approval request.
 * GET: its status, for the person who asked or an owner/admin (the waiting
 * upload polls this). POST `{decision: "approve"|"deny"}`: owner/admin
 * answers (Needs you); 409 once answered. Python re-checks both.
 */
import { NextResponse } from "next/server";

import { getPrincipal } from "@/lib/auth/principal";
import { canAdminister } from "@/lib/auth/roles";

import { NO_STORE, proxy } from "../proxy";

const ID_RE = /^ua_[A-Za-z0-9]{1,64}$/;

type Ctx = { params: Promise<{ id: string }> };

export async function GET(_request: Request, { params }: Ctx): Promise<NextResponse> {
  if (!(await getPrincipal())) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401, headers: NO_STORE });
  }
  const { id } = await params;
  if (!ID_RE.test(id)) {
    return NextResponse.json({ error: "not_found" }, { status: 404, headers: NO_STORE });
  }
  return proxy(`/api/upload-approvals/${id}`, { method: "GET" });
}

export async function POST(request: Request, { params }: Ctx): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401, headers: NO_STORE });
  }
  if (!canAdminister(principal)) {
    return NextResponse.json(
      { error: "forbidden", detail: "Only the owner or an admin can approve uploads." },
      { status: 403, headers: NO_STORE },
    );
  }
  const { id } = await params;
  if (!ID_RE.test(id)) {
    return NextResponse.json({ error: "not_found" }, { status: 404, headers: NO_STORE });
  }
  let decision: unknown;
  try {
    decision = ((await request.json()) as { decision?: unknown })?.decision;
  } catch {
    decision = undefined;
  }
  if (decision !== "approve" && decision !== "deny") {
    return NextResponse.json(
      { error: "bad_body", detail: "Send {decision: \"approve\" | \"deny\"}." },
      { status: 400, headers: NO_STORE },
    );
  }
  return proxy(`/api/upload-approvals/${id}/decision`, {
    method: "POST",
    json: { approve: decision === "approve" },
  });
}
