/**
 * POST /api/chat/new — BFF create-conversation (FG-20 Wave C1). Forwards to the
 * Python API `POST /api/sessions` under the bridged C1 principal and returns
 * the new session id for the mobile chat pane to open.
 */
import { NextResponse } from "next/server";

import { HermesApiError } from "@/lib/api/client";
import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";
import { targetProfileFromBody } from "@/lib/chat/profile";

export async function POST(request: Request): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  // A conversation belongs to the profile it was started in: created in that
  // profile's own session store, not the default one's.
  const body = await request.json().catch(() => ({}));
  try {
    const client = await apiClientForRequest({ profile: targetProfileFromBody(body) });
    const data = await client.createSession();
    return NextResponse.json(data);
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
