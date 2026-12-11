/**
 * GET /api/incomings/attention-count — how many flagged arrivals still wait
 * on the caller, for the landing Incomings tab badge.
 *
 * Profile-scoped like the list: `apiClientForRequest()` adds the session's
 * `?profile=`, so each profile counts only its own arrivals.
 */
import { NextResponse } from "next/server";

import { HermesApiError } from "@/lib/api/client";
import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";
import { targetProfileFromUrl } from "@/lib/chat/profile";

export async function GET(req?: Request): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  try {
    const client = await apiClientForRequest({
      profile: req ? targetProfileFromUrl(req.url) : undefined,
    });
    return NextResponse.json(await client.incomingsAttentionCount());
  } catch (err) {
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
}
