/**
 * POST /api/recordings/[id]/finalize — end a live capture: writes the
 * transcript files, kicks documents/RAG ingest, returns
 * `{id, status: "ready", duration_s, segment_count}`.
 */
import { NextResponse } from "next/server";

import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";

import { badRecordingRequest, forwardRecording, validRecordingId } from "../../proxy";

export async function POST(
  req: Request,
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
  const body = (await req.json().catch(() => ({}))) as {
    duration_s?: number;
    title?: string;
  };
  const client = await apiClientForRequest();
  return forwardRecording(() =>
    client.request(`/api/recordings/${encodeURIComponent(id)}/finalize`, {
      method: "POST",
      json: {
        ...(body.duration_s !== undefined ? { duration_s: body.duration_s } : {}),
        ...(body.title !== undefined ? { title: body.title } : {}),
      },
    }),
  );
}
