/**
 * POST /api/goals/[goalId]/metrics — attach a metric to the goal (upsert by
 * name upstream). A §8.1 human act; the Python layer refuses viewers/agents
 * and non-owners with the same 403 the rest of the goal surface returns.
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
  req: Request,
  { params }: { params: Promise<{ goalId: string }> },
): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  const { goalId } = await params;
  const body = (await req.json().catch(() => ({}))) as {
    name?: string;
    target?: number | null;
    current?: number | null;
    unit?: string;
    source_query?: string;
    cadence?: string;
    direction?: string;
  };
  const name = (body.name ?? "").trim();
  if (!name) {
    return NextResponse.json(
      { error: "invalid", detail: "metric name is required" },
      { status: 400 },
    );
  }
  try {
    const client = await apiClientForRequest();
    return NextResponse.json(
      await client.addGoalMetric(goalId, {
        ...body,
        name,
      }),
    );
  } catch (err) {
    return failure(err);
  }
}
