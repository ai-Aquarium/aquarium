/**
 * GET /api/work-queue — box-wide work queue snapshot.
 *
 * Owners and admins see all fields; members and viewers receive a read-only
 * view with other users' titles and refs redacted to null by the backend.
 */
import { NextResponse } from "next/server";

import { forwardWorkQueue } from "@/app/api/work-queue/proxy";
import { refuse } from "@/lib/api/admin-route";
import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";

export async function GET(): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) return refuse(null);
  const client = await apiClientForRequest();
  return forwardWorkQueue(() => client.workQueue());
}
