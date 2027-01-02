/**
 * POST /api/recordings/[id]/segments — append one audio chunk to a live
 * capture (`multipart/form-data` field `audio`, or JSON `{audio, mime_type,
 * client_t0_s?}`). The body is forwarded verbatim — content-type included,
 * since the multipart boundary lives in it — and the upstream answer passes
 * through untouched: `{segments: [Segment]}` on success, 404 when the session
 * is no longer `recording`.
 *
 * Not matched by `middleware` (a streaming request body); `guardBodyRoute`
 * applies the same checks the middleware would.
 */
import { NextResponse } from "next/server";

import { getPrincipal } from "@/lib/auth/principal";
import { guardBodyRoute } from "@/lib/http/body-route-guard";

import { badRecordingRequest, passthrough, recordingsUpstream, upstreamUnreachable, validRecordingId } from "../../proxy";

export async function POST(
  request: Request,
  ctx: { params: Promise<{ id: string }> },
): Promise<NextResponse> {
  const denied = await guardBodyRoute(request);
  if (denied) return denied;
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  const { id } = await ctx.params;
  if (!validRecordingId(id)) {
    return badRecordingRequest("bad_recording_id", "Invalid recording id.");
  }
  const contentType = request.headers.get("content-type") ?? "";
  if (
    !contentType.startsWith("multipart/form-data") &&
    !contentType.startsWith("application/json")
  ) {
    return badRecordingRequest(
      "unsupported_media_type",
      "Send the audio chunk as multipart/form-data or JSON.",
    );
  }
  let upstream: Response;
  try {
    upstream = await recordingsUpstream(`/api/recordings/${encodeURIComponent(id)}/segments`, {
      method: "POST",
      headers: { "content-type": contentType },
      // One VAD-window chunk (~5 s): buffered, not streamed — it is small.
      body: await request.arrayBuffer(),
    });
  } catch {
    return upstreamUnreachable();
  }
  return passthrough(upstream);
}
