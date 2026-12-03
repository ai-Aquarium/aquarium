/**
 * GET /api/goals/[goalId]/measurements/suggest — the deterministic
 * agent-proposed weight defaults (equal split across measurable metrics,
 * priority-normalised child weights). Adopting them never moves a score.
 *
 * Forwards to the Python `/api/registry/goals/{id}/measurements/suggest`
 * under the bridged C1 principal; C2 scoping lives upstream.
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
    return NextResponse.json(await client.suggestGoalMeasurements(goalId));
  } catch (err) {
    return failure(err);
  }
}
