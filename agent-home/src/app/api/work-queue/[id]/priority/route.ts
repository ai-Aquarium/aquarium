/**
 * POST /api/work-queue/[id]/priority — change a waiting unit's priority (1..5; owner/admin only).
 */
import { NextResponse } from "next/server";

import { forwardWorkQueue } from "@/app/api/work-queue/proxy";
import { BAD_JSON, readJsonBody, refuse } from "@/lib/api/admin-route";
import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";
import { canAdminister } from "@/lib/auth/roles";

export async function POST(
  request: Request,
  context: { params: Promise<{ id: string }> },
): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal || !canAdminister(principal)) return refuse(principal);
  const { id } = await context.params;
  if (!id || !id.trim()) {
    return NextResponse.json({ error: "bad_request", detail: "Unit id is required." }, { status: 400 });
  }
  const body = await readJsonBody(request);
  if (!body) return BAD_JSON();
  const priority = body.priority;
  if (typeof priority !== "number" || !Number.isInteger(priority) || priority < 1 || priority > 5) {
    return NextResponse.json(
      { error: "invalid_priority", detail: "Priority must be an integer from 1 to 5." },
      { status: 422 },
    );
  }
  const client = await apiClientForRequest();
  return forwardWorkQueue(() => client.setWorkQueuePriority(id, priority));
}
