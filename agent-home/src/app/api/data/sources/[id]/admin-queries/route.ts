/**
 * GET — Aquarium data's Admin queries list: every `site_db.admin_query`
 * request, newest first. Hermes allows only the box owner and admins.
 */
import { NextResponse } from "next/server";

import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";
import { hermesError, unauthenticated } from "@/app/api/sites/_shared";

type Ctx = { params: Promise<{ id: string }> };

export async function GET(req: Request, ctx: Ctx): Promise<NextResponse> {
  if (!(await getPrincipal())) return unauthenticated();
  const { id } = await ctx.params;
  const url = new URL(req.url);
  const offset = Number(url.searchParams.get("offset") ?? 0);
  try {
    const page = await (await apiClientForRequest()).adminQueries(id, {
      outcome: url.searchParams.get("outcome") ?? undefined,
      offset: Number.isFinite(offset) && offset > 0 ? Math.floor(offset) : 0,
    });
    return NextResponse.json(page);
  } catch (err) {
    return hermesError(err);
  }
}
