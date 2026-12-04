/** PUT / DELETE — edit or remove one test question. */
import { NextResponse } from "next/server";

import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";
import { hermesError, objectBody, unauthenticated } from "@/app/api/sites/_shared";

import { questionBody } from "../shared";

type Ctx = { params: Promise<{ id: string; qid: string }> };

export async function PUT(req: Request, ctx: Ctx): Promise<NextResponse> {
  if (!(await getPrincipal())) return unauthenticated();
  const { id, qid } = await ctx.params;
  const body = await objectBody(req);
  if (body instanceof NextResponse) return body;
  const q = questionBody(body);
  if (q instanceof NextResponse) return q;
  try {
    return NextResponse.json(await (await apiClientForRequest()).updateEvalQuestion(id, qid, q));
  } catch (err) {
    return hermesError(err);
  }
}

export async function DELETE(_req: Request, ctx: Ctx): Promise<NextResponse> {
  if (!(await getPrincipal())) return unauthenticated();
  const { id, qid } = await ctx.params;
  try {
    return NextResponse.json(await (await apiClientForRequest()).deleteEvalQuestion(id, qid));
  } catch (err) {
    return hermesError(err);
  }
}
