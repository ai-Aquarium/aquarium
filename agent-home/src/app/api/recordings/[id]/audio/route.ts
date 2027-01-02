/**
 * GET /api/recordings/[id]/audio — proxy the stored audio for the detail
 * page's `<audio>` element. `Range` is forwarded so seek works, and the
 * upstream status/content headers pass through verbatim.
 */
import { NextResponse } from "next/server";

import { getPrincipal } from "@/lib/auth/principal";

import { badRecordingRequest, recordingsUpstream, upstreamUnreachable, validRecordingId } from "../../proxy";

const PASSTHROUGH_HEADERS = [
  "content-type",
  "content-length",
  "content-range",
  "accept-ranges",
  "etag",
] as const;

export async function GET(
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
  const headers: Record<string, string> = {};
  const range = req.headers.get("range");
  if (range) headers["range"] = range;
  let upstream: Response;
  try {
    upstream = await recordingsUpstream(`/api/recordings/${encodeURIComponent(id)}/audio`, {
      headers,
    });
  } catch {
    return upstreamUnreachable();
  }
  const out = new Headers();
  for (const name of PASSTHROUGH_HEADERS) {
    const value = upstream.headers.get(name);
    if (value) out.set(name, value);
  }
  if (!out.has("content-type")) out.set("content-type", "application/octet-stream");
  return new NextResponse(upstream.body, { status: upstream.status, headers: out });
}
