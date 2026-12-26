/**
 * GET /api/clones/[id] — fetch a single clone record with status and queue position.
 */
import { NextResponse } from "next/server";

import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";

import { badCloneRequest, forwardClone, validCloneId } from "../proxy";

export async function GET(
  _request: Request,
  ctx: { params: Promise<{ id: string }> },
): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  const { id } = await ctx.params;
  if (!validCloneId(id)) {
    return badCloneRequest("bad_clone_id", "Invalid clone id.");
  }
  const client = await apiClientForRequest();
  return forwardClone(() => client.request(`/api/app-clones/${encodeURIComponent(id)}`));
}
