/**
 * POST /api/work-queue/[id]/cancel — cancel a waiting unit (owner/admin only).
 */
import { NextResponse } from "next/server";

import { forwardWorkQueue } from "@/app/api/work-queue/proxy";
import { refuse } from "@/lib/api/admin-route";
import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";
import { canAdminister } from "@/lib/auth/roles";

export async function POST(
  _request: Request,
  context: { params: Promise<{ id: string }> },
): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal || !canAdminister(principal)) return refuse(principal);
  const { id } = await context.params;
  if (!id || !id.trim()) {
    return NextResponse.json({ error: "bad_request", detail: "Unit id is required." }, { status: 400 });
  }
  const client = await apiClientForRequest();
  return forwardWorkQueue(() => client.cancelWorkQueueUnit(id));
}
