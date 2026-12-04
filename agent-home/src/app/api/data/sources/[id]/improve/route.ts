/**
 * Improve dictionary — GET the source's last run and which tools can run,
 * POST to start a run (one per source; Hermes refuses a second with 409),
 * DELETE to stop it. Only the source's owner, an admin or the box owner.
 */
import { NextResponse } from "next/server";

import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";
import { hermesError, objectBody, unauthenticated } from "@/app/api/sites/_shared";

type Ctx = { params: Promise<{ id: string }> };

const strings = (v: unknown): v is string[] => Array.isArray(v) && v.every((s) => typeof s === "string");

export async function GET(_req: Request, ctx: Ctx): Promise<NextResponse> {
  if (!(await getPrincipal())) return unauthenticated();
  const { id } = await ctx.params;
  try {
    return NextResponse.json(await (await apiClientForRequest()).improveState(id));
  } catch (err) {
    return hermesError(err);
  }
}

export async function POST(req: Request, ctx: Ctx): Promise<NextResponse> {
  if (!(await getPrincipal())) return unauthenticated();
  const { id } = await ctx.params;
  const body = await objectBody(req);
  if (body instanceof NextResponse) return body;
  if (!strings(body.tools) || (body.schemas !== undefined && !strings(body.schemas))) {
    return NextResponse.json({ error: "invalid_body", detail: "Give tools (and schemas) as lists of names." }, { status: 400 });
  }
  try {
    const out = await (await apiClientForRequest()).startImprove(id, { tools: body.tools, schemas: body.schemas as string[] | undefined });
    return NextResponse.json(out, { status: 202 });
  } catch (err) {
    return hermesError(err);
  }
}

export async function DELETE(_req: Request, ctx: Ctx): Promise<NextResponse> {
  if (!(await getPrincipal())) return unauthenticated();
  const { id } = await ctx.params;
  try {
    return NextResponse.json(await (await apiClientForRequest()).stopImprove(id));
  } catch (err) {
    return hermesError(err);
  }
}
