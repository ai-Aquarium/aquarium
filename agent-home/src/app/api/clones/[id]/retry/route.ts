/**
 * POST /api/clones/[id]/retry — retry a failed web-app capture (signed-in).
 */
import { NextResponse } from "next/server";

import { readBody } from "@/app/api/projects/hermes-bridge";
import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";

import { badCloneRequest, forwardClone, validCloneId } from "../../proxy";

export async function POST(
  request: Request,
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
  const body = await readBody(request);
  const client = await apiClientForRequest();
  return forwardClone(() =>
    client.request(`/api/app-clones/${encodeURIComponent(id)}/retry`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  );
}
