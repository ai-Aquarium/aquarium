/**
 * POST /api/goals/[goalId]/atlas/versions/[v]/restore — copy the chosen
 * version forward as a NEW version (PR7). History is append-only: the old
 * rows and the live `goal_correlations` are never mutated.
 *
 * A §8.1 human act upstream: the Python layer refuses without a verified
 * interactive subject (403), scopes the goal by C2 (404), and refuses a
 * non-owner's write (403).
 */
import { NextResponse } from "next/server";

import { HermesApiError } from "@/lib/api/client";
import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";

function failure(err: unknown): NextResponse {
  if (err instanceof HermesApiError) {
    return NextResponse.json(
      { error: "api_error", detail: err.message },
      { status: err.status },
    );
  }
  return NextResponse.json(
    { error: "api_unreachable", detail: "The AI layer could not be reached." },
    { status: 502 },
  );
}

export async function POST(
  _req: Request,
  { params }: { params: Promise<{ goalId: string; v: string }> },
): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  const { goalId, v } = await params;
  const version = Number(v);
  if (!Number.isInteger(version) || version < 1) {
    return NextResponse.json({ error: "bad_version" }, { status: 400 });
  }
  try {
    const client = await apiClientForRequest();
    return NextResponse.json(
      await client.restoreGoalAtlasVersion(goalId, version),
    );
  } catch (err) {
    return failure(err);
  }
}
