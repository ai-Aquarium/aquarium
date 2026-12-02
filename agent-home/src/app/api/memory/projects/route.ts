/**
 * GET /api/memory/projects — the projects with points on the caller's memory
 * map (FG-39), for the map's scope picker. Forwards to the Python API
 * `GET /api/memory/explorer/projects` under the bridged C1 principal.
 */
import { NextResponse } from "next/server";

import { HermesApiError, ownersParam } from "@/lib/api/client";
import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";

export async function GET(req: Request): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  try {
    const client = await apiClientForRequest();
    const sp = new URL(req.url).searchParams;
    return NextResponse.json(await client.memoryMapProjects(ownersParam(sp.get("owners"))));
  } catch (err) {
    if (err instanceof HermesApiError) {
      return NextResponse.json(
        { error: "api_error", detail: err.message },
        { status: err.status },
      );
    }
    return NextResponse.json(
      { error: "api_unreachable", detail: "The AI layer could not be reached." },
      { status: 502 },
    );
  }
}
