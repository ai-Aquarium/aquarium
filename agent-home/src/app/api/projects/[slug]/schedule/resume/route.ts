/**
 * POST /api/projects/:slug/schedule/resume — resume a paused project schedule;
 * lead or admin only upstream. 409 when the project has no schedule.
 */
import { NextResponse } from "next/server";

import { withPrincipal } from "../../../hermes-bridge";

export async function POST(
  _req: Request,
  { params }: { params: Promise<{ slug: string }> },
): Promise<NextResponse> {
  const { slug } = await params;
  return withPrincipal((client) => client.resumeProjectSchedule(slug));
}
