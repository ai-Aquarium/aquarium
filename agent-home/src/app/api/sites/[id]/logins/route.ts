/**
 * POST /api/sites/{id}/logins — add a named login (site owner only; Hermes checks).
 * Secrets go straight to Hermes, which stores them encrypted under the owner.
 */
import { NextResponse } from "next/server";

import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";
import type { SiteLoginInput } from "@/types/sites";
import { hermesError, objectBody, unauthenticated } from "@/app/api/sites/_shared";

type Ctx = { params: Promise<{ id: string }> };

export async function POST(req: Request, ctx: Ctx): Promise<NextResponse> {
  if (!(await getPrincipal())) return unauthenticated();
  const { id } = await ctx.params;
  const body = await objectBody(req);
  if (body instanceof NextResponse) return body;
  try {
    const client = await apiClientForRequest();
    return NextResponse.json(await client.addSiteLogin(id, body as SiteLoginInput));
  } catch (err) {
    return hermesError(err);
  }
}
