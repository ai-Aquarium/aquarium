/**
 * POST /api/goals/[goalId]/metrics/[name]/primary — designate the goal's one
 * comparable measure. Forwards to the Python goal measurements API under the
 * bridged C1 principal; a §8.1 human act there.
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
  { params }: { params: Promise<{ goalId: string; name: string }> },
): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  const { goalId, name } = await params;
  try {
    const client = await apiClientForRequest();
    return NextResponse.json(
      await client.setGoalPrimaryMetric(goalId, name),
    );
  } catch (err) {
    return failure(err);
  }
}
