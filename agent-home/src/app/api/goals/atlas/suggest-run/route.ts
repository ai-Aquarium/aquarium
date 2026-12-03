/**
 * POST /api/goals/atlas/suggest-run — spawn the Goal Atlas suggestion pass
 * in the background ("Evaluate now").
 *
 * Forwards to the Python `/api/registry/goals/atlas/suggest-run` under the
 * bridged C1 principal; that route is §8.1-gated server-side, so this proxy
 * does not re-implement the gate. Poll
 * `/api/goals/atlas/suggest-run/status` for progress.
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

export async function POST(): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  try {
    const client = await apiClientForRequest();
    return NextResponse.json(await client.runGoalSuggestionPass());
  } catch (err) {
    return failure(err);
  }
}
