/**
 * GET /api/recordings/[id] — one recording with its segments and `audio_url`.
 * PATCH /api/recordings/[id] — `{title?, starred?}` (the only editable fields).
 * DELETE /api/recordings/[id] — removes audio + transcript + rows → 204.
 */
import { NextResponse } from "next/server";

import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";

import { badRecordingRequest, forwardRecording, recordingApiError, validRecordingId } from "../proxy";

type Ctx = { params: Promise<{ id: string }> };

export async function GET(_req: Request, ctx: Ctx): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  const { id } = await ctx.params;
  if (!validRecordingId(id)) {
    return badRecordingRequest("bad_recording_id", "Invalid recording id.");
  }
  const client = await apiClientForRequest();
  return forwardRecording(() => client.request(`/api/recordings/${encodeURIComponent(id)}`));
}

export async function PATCH(req: Request, ctx: Ctx): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  const { id } = await ctx.params;
  if (!validRecordingId(id)) {
    return badRecordingRequest("bad_recording_id", "Invalid recording id.");
  }
  const body = (await req.json().catch(() => ({}))) as {
    title?: string;
    starred?: boolean;
  };
  const client = await apiClientForRequest();
  return forwardRecording(() =>
    client.request(`/api/recordings/${encodeURIComponent(id)}`, {
      method: "PATCH",
      json: {
        ...(body.title !== undefined ? { title: body.title } : {}),
        ...(body.starred !== undefined ? { starred: body.starred } : {}),
      },
    }),
  );
}

export async function DELETE(_req: Request, ctx: Ctx): Promise<NextResponse> {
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
    await client.request(`/api/recordings/${encodeURIComponent(id)}`, { method: "DELETE" });
    return new NextResponse(null, { status: 204 });
  } catch (err) {
    return recordingApiError(err);
  }
}
