/**
 * PATCH / DELETE /api/sites/{id}/logins/{name} — change or remove one named
 * login (site owner only; Hermes checks).
 */
import { NextResponse } from "next/server";

import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";
import type { SiteLoginInput } from "@/types/sites";
import { hermesError, objectBody, unauthenticated } from "@/app/api/sites/_shared";

type Ctx = { params: Promise<{ id: string; name: string }> };

export async function PATCH(req: Request, ctx: Ctx): Promise<NextResponse> {
  if (!(await getPrincipal())) return unauthenticated();
  const { id, name } = await ctx.params;
  const body = await objectBody(req);
  if (body instanceof NextResponse) return body;
  try {
    const client = await apiClientForRequest();
    return NextResponse.json(await client.updateSiteLogin(id, name, body as SiteLoginInput));
  } catch (err) {
    return hermesError(err);
  }
}

export async function DELETE(_req: Request, ctx: Ctx): Promise<NextResponse> {
  if (!(await getPrincipal())) return unauthenticated();
  const { id, name } = await ctx.params;
  try {
    const client = await apiClientForRequest();
    return NextResponse.json(await client.removeSiteLogin(id, name));
  } catch (err) {
    return hermesError(err);
  }
}
