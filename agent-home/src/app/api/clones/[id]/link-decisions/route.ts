/**
 * POST /api/clones/[id]/link-decisions — answer what the original's links do in the clone (owner/admin only).
 */
import { NextResponse } from "next/server";

import { readBody } from "@/app/api/projects/hermes-bridge";
import { refuse } from "@/lib/api/admin-route";
import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";
import { canAdminister } from "@/lib/auth/roles";

import { badCloneRequest, forwardClone, validCloneId } from "../../proxy";

export async function POST(
  request: Request,
  ctx: { params: Promise<{ id: string }> },
): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal || !canAdminister(principal)) return refuse(principal);
  const { id } = await ctx.params;
  if (!validCloneId(id)) {
    return badCloneRequest("bad_clone_id", "Invalid clone id.");
  }
  const body = await readBody(request);
  if (!Array.isArray(body.decisions) || body.decisions.length === 0) {
    return badCloneRequest("missing_decisions", "At least one link decision is required.");
  }
  const client = await apiClientForRequest();
  return forwardClone(() =>
    client.request(`/api/app-clones/${encodeURIComponent(id)}/link-decisions`, {
      method: "POST",
      body: JSON.stringify({ decisions: body.decisions }),
    }),
  );
}
