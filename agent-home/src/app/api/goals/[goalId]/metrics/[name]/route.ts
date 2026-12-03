/**
 * PATCH /api/goals/[goalId]/metrics/[name] — partial field update
 * (`target: null` clears it; `current` rides the measurement note path).
 * DELETE /api/goals/[goalId]/metrics/[name] — remove the metric.
 *
 * Both forward to the Python goal measurements API under the bridged C1
 * principal — writes are §8.1 human acts there.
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

async function nameParam(params: Promise<{ goalId: string; name: string }>) {
  // Next decodes the segment once already — decodeURIComponent again would
  // corrupt a metric name that itself contains a '%'.
  return params;
}

export async function PATCH(
  req: Request,
  { params }: { params: Promise<{ goalId: string; name: string }> },
): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  const { goalId, name } = await nameParam(params);
  const body = (await req.json().catch(() => ({}))) as {
    target?: number | null;
    current?: number | null;
    unit?: string;
    source_query?: string;
    cadence?: string;
    direction?: string;
  };
  try {
    const client = await apiClientForRequest();
    return NextResponse.json(await client.updateGoalMetric(goalId, name, body));
  } catch (err) {
    return failure(err);
  }
}

export async function DELETE(
  _req: Request,
  { params }: { params: Promise<{ goalId: string; name: string }> },
): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  const { goalId, name } = await nameParam(params);
  try {
    const client = await apiClientForRequest();
    return NextResponse.json(await client.deleteGoalMetric(goalId, name));
  } catch (err) {
    return failure(err);
  }
}
