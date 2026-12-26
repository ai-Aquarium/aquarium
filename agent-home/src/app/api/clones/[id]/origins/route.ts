/**
 * PATCH /api/clones/[id]/origins — update allowed origins on a clone request (owner/admin only).
 */
import { NextResponse } from "next/server";

import { readBody } from "@/app/api/projects/hermes-bridge";
import { refuse } from "@/lib/api/admin-route";
import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";
import { canAdminister } from "@/lib/auth/roles";

import { badCloneRequest, forwardClone, validCloneId } from "../../proxy";

export async function PATCH(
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
  const origins = Array.isArray(body.allowed_origins)
    ? body.allowed_origins.filter((u): u is string => typeof u === "string" && u.trim().length > 0)
    : [];
  if (origins.length === 0) {
    return badCloneRequest("missing_origins", "At least one allowed origin is required.");
  }
  const client = await apiClientForRequest();
  return forwardClone(() =>
    client.request(`/api/app-clones/${encodeURIComponent(id)}/origins`, {
      method: "PATCH",
      body: JSON.stringify({ allowed_origins: origins.map((o) => o.trim()) }),
    }),
  );
}
