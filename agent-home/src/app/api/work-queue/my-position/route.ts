/**
 * GET /api/work-queue/my-position — signed-in caller's place in line per resource.
 */
import { NextResponse } from "next/server";

import { forwardWorkQueue } from "@/app/api/work-queue/proxy";
import { refuse } from "@/lib/api/admin-route";
import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";

export async function GET(request: Request): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) return refuse(null);
  const url = new URL(request.url);
  const resource = url.searchParams.get("resource") ?? undefined;
  const client = await apiClientForRequest();
  return forwardWorkQueue(() => client.workQueueMyPosition(resource));
}
