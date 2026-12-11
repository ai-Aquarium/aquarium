/**
 * /api/activity/finished — recently finished chats, project chats and project
 * runs for the signed-in caller alone (never widened by `owners=`).
 *
 * An upstream failure is a 502 (never an empty list), so the FinishedView bar
 * keeps its last good rows on transient errors. An upstream 401 stays a 401.
 */
import { NextResponse } from "next/server";

import { isUpstreamUnauthenticated } from "@/lib/api/client";
import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";
import type { ActivityFinished } from "@/types";

export async function GET(): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  const client = await apiClientForRequest();
  try {
    const res = await client.activityFinished();
    const body: ActivityFinished = {
      items: Array.isArray(res?.items) ? res.items : [],
    };
    return NextResponse.json(body);
  } catch (err) {
    if (isUpstreamUnauthenticated(err)) {
      return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
    }
    return NextResponse.json({ error: "upstream unavailable" }, { status: 502 });
  }
}
