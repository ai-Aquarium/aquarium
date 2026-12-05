/**
 * /api/sites/{id}/live-sign-in — Sign in with live browser (site owner only;
 * Hermes checks). POST (?login=<name>) opens the server browser, GET reports it,
 * DELETE closes it.
 */
import { NextResponse } from "next/server";

import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";
import { hermesError, unauthenticated } from "@/app/api/sites/_shared";

type Ctx = { params: Promise<{ id: string }> };

async function forward(ctx: Ctx, action: "start" | "status" | "cancel", login?: string): Promise<NextResponse> {
  const { id } = await ctx.params;
  try {
    const client = await apiClientForRequest();
    return NextResponse.json(await client.liveSignIn(id, action, login));
  } catch (err) {
    return hermesError(err);
  }
}

export async function POST(req: Request, ctx: Ctx): Promise<NextResponse> {
  if (!(await getPrincipal())) return unauthenticated();
  return forward(ctx, "start", new URL(req.url).searchParams.get("login") ?? undefined);
}

export async function GET(_req: Request, ctx: Ctx): Promise<NextResponse> {
  if (!(await getPrincipal())) return unauthenticated();
  return forward(ctx, "status");
}

export async function DELETE(_req: Request, ctx: Ctx): Promise<NextResponse> {
  if (!(await getPrincipal())) return unauthenticated();
  return forward(ctx, "cancel");
}
