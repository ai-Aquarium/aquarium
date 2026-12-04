/** GET / POST — a source's test questions for Measure answer accuracy (optional). */
import { NextResponse } from "next/server";

import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";
import { hermesError, objectBody, unauthenticated } from "@/app/api/sites/_shared";

import { questionBody } from "./shared";

type Ctx = { params: Promise<{ id: string }> };

export async function GET(_req: Request, ctx: Ctx): Promise<NextResponse> {
  if (!(await getPrincipal())) return unauthenticated();
  const { id } = await ctx.params;
  try {
    return NextResponse.json(await (await apiClientForRequest()).evalQuestions(id));
  } catch (err) {
    return hermesError(err);
  }
}

export async function POST(req: Request, ctx: Ctx): Promise<NextResponse> {
  if (!(await getPrincipal())) return unauthenticated();
  const { id } = await ctx.params;
  const body = await objectBody(req);
  if (body instanceof NextResponse) return body;
  const q = questionBody(body);
  if (q instanceof NextResponse) return q;
  try {
    return NextResponse.json(await (await apiClientForRequest()).addEvalQuestion(id, q), { status: 201 });
  } catch (err) {
    return hermesError(err);
  }
}
