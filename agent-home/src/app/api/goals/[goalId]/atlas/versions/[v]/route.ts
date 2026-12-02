/**
 * GET /api/goals/[goalId]/atlas/versions/[v] — one recorded graph version:
 * the full snapshot + delta that backs the Atlas view/compare modes (PR7).
 *
 * Forwards to the Python `/api/registry/goals/{id}/atlas/versions/{v}` under
 * the bridged C1 principal. Authorisation is not re-implemented here: a goal
 * the caller cannot read — or a version that does not exist — arrives as the
 * same 404 (C2).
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
    return NextResponse.json(await client.getGoalAtlasVersion(goalId, version));
  } catch (err) {
    return failure(err);
  }
}
