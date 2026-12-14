/**
 * POST /api/projects/:slug/schedule/resume-prompt/:runId/dismiss — dismiss a
 * `schedule_resume` Needs You prompt ("Keep paused").
 */
import type { NextResponse } from "next/server";

import { withPrincipal } from "@/app/api/projects/hermes-bridge";

export async function POST(
  _req: Request,
  { params }: { params: Promise<{ slug: string; runId: string }> },
): Promise<NextResponse> {
  const { slug, runId } = await params;
  return withPrincipal((client) => client.dismissScheduleResumePrompt(slug, runId));
}
