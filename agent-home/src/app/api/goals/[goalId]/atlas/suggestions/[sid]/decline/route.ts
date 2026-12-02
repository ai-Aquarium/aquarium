/**
 * POST /api/goals/[goalId]/atlas/suggestions/[sid]/decline — tombstone one
 * pending suggestion so it is never re-offered.
 *
 * Same §8.1 human-act gate as activate: the Python layer refuses a
 * session-less caller (403), an invisible goal or unknown sid (404) and a
 * non-owner's write (403); re-declining answers idempotently and declining
 * an active row is a 409.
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
  { params }: { params: Promise<{ goalId: string; sid: string }> },
): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  const { goalId, sid } = await params;
  try {
    const client = await apiClientForRequest();
    return NextResponse.json(await client.declineGoalSuggestion(goalId, sid));
  } catch (err) {
    return failure(err);
  }
}
