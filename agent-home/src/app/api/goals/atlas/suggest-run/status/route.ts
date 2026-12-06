/**
 * GET /api/goals/atlas/suggest-run/status — whether the spawned
 * `goal-suggest` action ("Evaluate now") is still running, and its exit code.
 *
 * Forwards to the Python `/api/registry/goals/atlas/suggest-run/status` under
 * the bridged C1 principal. Anyone who may start the pass may poll it; the
 * admin-only action log tail is not exposed.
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

export async function GET(): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  try {
    const client = await apiClientForRequest();
    return NextResponse.json(await client.getGoalSuggestionPassStatus());
  } catch (err) {
    return failure(err);
  }
}
