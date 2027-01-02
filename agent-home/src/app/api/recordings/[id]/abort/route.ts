/**
 * POST /api/recordings/[id]/abort — discard a live session and its buffered
 * audio → 204.
 */
import { NextResponse } from "next/server";

import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";

import { badRecordingRequest, recordingApiError, validRecordingId } from "../../proxy";

export async function POST(
  _req: Request,
  ctx: { params: Promise<{ id: string }> },
): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  const { id } = await ctx.params;
  if (!validRecordingId(id)) {
    return badRecordingRequest("bad_recording_id", "Invalid recording id.");
  }
  try {
    const client = await apiClientForRequest();
    await client.request(`/api/recordings/${encodeURIComponent(id)}/abort`, { method: "POST" });
    return new NextResponse(null, { status: 204 });
  } catch (err) {
    return recordingApiError(err);
  }
}
