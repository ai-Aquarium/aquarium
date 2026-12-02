/**
 * GET /api/goals/[goalId]/atlas — the Goal Atlas payload (one goal plus its
 * metrics, expanded hierarchy, correlation edges and agents rail).
 *
 * Forwards to the Python `/api/registry/goals/{id}/atlas` under the bridged
 * C1 principal. `?agent=` scopes the edges to one profile's contribution.
 * Authorisation is *not* re-implemented here: the Python layer scopes by C2,
 * so a goal the caller cannot read arrives as the same 404 a missing one does.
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

export async function GET(
  req: Request,
  { params }: { params: Promise<{ goalId: string }> },
): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  const { goalId } = await params;
  const agent = new URL(req.url).searchParams.get("agent") ?? undefined;
  try {
    const client = await apiClientForRequest();
    return NextResponse.json(await client.getGoalAtlas(goalId, { agent }));
  } catch (err) {
    return failure(err);
  }
}
