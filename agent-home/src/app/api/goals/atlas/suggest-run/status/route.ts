/**
 * GET /api/goals/atlas/suggest-run/status — liveness + log tail for the
 * spawned `goal-suggest` action ("Evaluate now" progress).
 *
 * Forwards to the Python `/api/actions/goal-suggest/status` under the
 * bridged C1 principal — the upstream `_ADMIN` gate decides.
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
    return NextResponse.json(await client.getActionStatus("goal-suggest"));
  } catch (err) {
    return failure(err);
  }
}
