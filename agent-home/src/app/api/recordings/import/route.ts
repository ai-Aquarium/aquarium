/**
 * POST /api/recordings/import — import an audio file for asynchronous
 * transcription (`multipart/form-data` file → `{id, status: "processing"}`;
 * the client then polls `GET /api/recordings/{id}`).
 *
 * The multipart body is forwarded verbatim — the boundary lives in the
 * content-type, so both go upstream untouched. Not matched by `middleware`
 * (a streaming request body); `guardBodyRoute` applies the same checks.
 */
import { NextResponse } from "next/server";

import { getPrincipal } from "@/lib/auth/principal";
import { guardBodyRoute } from "@/lib/http/body-route-guard";

import { badRecordingRequest, passthrough, recordingsUpstream, upstreamUnreachable } from "../proxy";

export async function POST(request: Request): Promise<NextResponse> {
  const denied = await guardBodyRoute(request);
  if (denied) return denied;
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  const contentType = request.headers.get("content-type") ?? "";
  if (!contentType.startsWith("multipart/form-data")) {
    return badRecordingRequest(
      "unsupported_media_type",
      "Send the file as multipart/form-data.",
    );
  }
  let upstream: Response;
  try {
    upstream = await recordingsUpstream("/api/recordings/import", {
      method: "POST",
      headers: { "content-type": contentType },
      body: await request.arrayBuffer(),
    });
  } catch {
    return upstreamUnreachable();
  }
  return passthrough(upstream);
}
