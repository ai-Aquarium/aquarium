/**
 * POST /api/goals/[goalId]/atlas/suggestions/[sid]/activate — run the
 * mechanism one pending suggestion proposes and mark it active.
 *
 * A §8.1 human act: the Python layer refuses without a verified interactive
 * subject (403), scopes the goal by C2 (404), refuses a non-owner's write
 * (403), answers an already-decided row per its own rules (idempotent
 * re-activate, 409 across states) and maps an executor failure to 502. The
 * body forwards optional overrides (a `new_metric` name, an `adopt_input`
 * metric binding).
 */
import { NextResponse } from "next/server";

import { HermesApiError } from "@/lib/api/client";
import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";
import type { GoalSuggestionActivateInput } from "@/types";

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
  { params }: { params: Promise<{ goalId: string; sid: string }> },
): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  const { goalId, sid } = await params;
  let input: GoalSuggestionActivateInput = {};
  try {
    const body: unknown = await req.json();
    if (body && typeof body === "object") {
      input = body as GoalSuggestionActivateInput;
    }
  } catch {
    // An empty body is a plain activate.
  }
  try {
    const client = await apiClientForRequest();
    return NextResponse.json(
      await client.activateGoalSuggestion(goalId, sid, input),
    );
  } catch (err) {
    return failure(err);
  }
}
