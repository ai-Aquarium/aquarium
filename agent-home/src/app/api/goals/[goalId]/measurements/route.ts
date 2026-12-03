/**
 * GET /api/goals/[goalId]/measurements — the goal's metrics, stored weight
 * maps and the children's rollup weights (settings → entity-goal).
 * PUT /api/goals/[goalId]/measurements — merge `weights` and/or
 * `child_weights` into the goal's evaluation method.
 *
 * Forwards to the Python `/api/registry/goals/{id}/measurements` under the
 * bridged C1 principal. Authorisation is *not* re-implemented here: reads are
 * C2-scoped upstream (an unreadable goal is the same 404 as a missing one)
 * and writes pass the §8.1 human-act gate plus the owner/goal-owner check.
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
  { params }: { params: Promise<{ goalId: string }> },
): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  const { goalId } = await params;
  try {
    const client = await apiClientForRequest();
    return NextResponse.json(await client.getGoalMeasurements(goalId));
  } catch (err) {
    return failure(err);
  }
}

export async function PUT(
  req: Request,
  { params }: { params: Promise<{ goalId: string }> },
): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  const { goalId } = await params;
  const body = (await req.json().catch(() => ({}))) as {
    weights?: Record<string, number>;
    child_weights?: Record<string, number>;
  };
  if (body.weights === undefined && body.child_weights === undefined) {
    return NextResponse.json(
      { error: "invalid", detail: "nothing to update" },
      { status: 400 },
    );
  }
  try {
    const client = await apiClientForRequest();
    return NextResponse.json(
      await client.putGoalMeasurements(goalId, {
        weights: body.weights,
        child_weights: body.child_weights,
      }),
    );
  } catch (err) {
    return failure(err);
  }
}
