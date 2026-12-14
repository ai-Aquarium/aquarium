/**
 * POST /api/needs-you/:id/dismiss — dismiss a Needs You entry (e.g.
 * `schedule_resume` "Keep paused") by proxying to the upstream Hermes API.
 */
import { NextResponse } from "next/server";

import { HermesApiError } from "@/lib/api/client";
import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";
import { targetProfileFromUrl } from "@/lib/chat/profile";

export async function POST(
  request: Request,
  { params }: { params: Promise<{ id: string }> },
): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  const { id } = await params;
  if (!id || !id.trim()) {
    return NextResponse.json({ error: "invalid_id", detail: "A Needs You id is required." }, { status: 400 });
  }
  try {
    const client = await apiClientForRequest({ profile: targetProfileFromUrl(request.url) });
    const resp = await client.dismissNeedsYou(id);
    return NextResponse.json(resp);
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
