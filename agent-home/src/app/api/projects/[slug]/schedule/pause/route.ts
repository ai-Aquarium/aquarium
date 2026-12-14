/**
 * POST /api/projects/:slug/schedule/pause — pause the project's attached
 * schedule with a required reason (3–200 chars); lead or admin only upstream.
 * 422 when reason is missing/too short/too long; 409 when no schedule exists.
 */
import { NextResponse } from "next/server";

import { readBody, withPrincipal } from "../../../hermes-bridge";

const MIN_REASON_LEN = 3;
const MAX_REASON_LEN = 200;

export async function POST(
  req: Request,
  { params }: { params: Promise<{ slug: string }> },
): Promise<NextResponse> {
  const { slug } = await params;
  const body = await readBody(req);
  const reason = typeof body.reason === "string" ? body.reason.trim() : "";
  if (reason.length < MIN_REASON_LEN || reason.length > MAX_REASON_LEN) {
    return NextResponse.json(
      {
        error: "invalid_request",
        detail: `A pause reason is required (${MIN_REASON_LEN}–${MAX_REASON_LEN} characters).`,
      },
      { status: 422 },
    );
  }
  return withPrincipal((client) => client.pauseProjectSchedule(slug, reason));
}
