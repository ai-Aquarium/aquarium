/**
 * /api/sites/{id}/live-sign-in/{screen|input|save} — the live browser's screen
 * (JPEG), a click / key / text for it, and Save session. Hermes checks the
 * caller is the site's owner.
 */
import { NextResponse } from "next/server";

import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";
import type { SiteLiveInput } from "@/types/sites";
import { hermesError, objectBody, unauthenticated } from "@/app/api/sites/_shared";

type Ctx = { params: Promise<{ id: string; action: string }> };

export async function GET(_req: Request, ctx: Ctx): Promise<Response> {
  if (!(await getPrincipal())) return unauthenticated();
  const { id, action } = await ctx.params;
  if (action !== "screen") return NextResponse.json({ error: "not_found" }, { status: 404 });
  try {
    const client = await apiClientForRequest();
    const upstream = await client.liveSignInScreen(id);
    return new Response(upstream.body, {
      status: 200,
      headers: { "content-type": "image/jpeg", "cache-control": "private, no-store", "x-content-type-options": "nosniff" },
    });
  } catch (err) {
    return hermesError(err);
  }
}

export async function POST(req: Request, ctx: Ctx): Promise<NextResponse> {
  if (!(await getPrincipal())) return unauthenticated();
  const { id, action } = await ctx.params;
  if (action !== "input" && action !== "save") return NextResponse.json({ error: "not_found" }, { status: 404 });
  const body = await objectBody(req);
  if (body instanceof NextResponse) return body;
  try {
    const client = await apiClientForRequest();
    if (action === "save") return NextResponse.json(await client.saveLiveSignIn(id));
    return NextResponse.json(await client.liveSignInInput(id, body as unknown as SiteLiveInput));
  } catch (err) {
    return hermesError(err);
  }
}
