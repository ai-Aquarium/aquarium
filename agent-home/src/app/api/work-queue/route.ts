/**
 * GET /api/work-queue — box-wide work queue snapshot (owner/admin only).
 */
import { NextResponse } from "next/server";

import { forwardWorkQueue } from "@/app/api/work-queue/proxy";
import { refuse } from "@/lib/api/admin-route";
import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";
import { canAdminister } from "@/lib/auth/roles";

export async function GET(): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal || !canAdminister(principal)) return refuse(principal);
  const client = await apiClientForRequest();
  return forwardWorkQueue(() => client.workQueue());
}
