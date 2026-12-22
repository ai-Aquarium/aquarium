/**
 * GET /api/tools/apps/[name]/hosting — read an adopted external solution's
 * composable hosting record (returns `{ hosting: null }` for local/legacy apps).
 */
import { NextResponse } from "next/server";

import { withPrincipal } from "@/app/api/projects/hermes-bridge";
import { appCall, toolPath, type AppCtx } from "@/app/api/tools/apps/bridge";

export async function GET(request: Request, ctx: AppCtx): Promise<NextResponse> {
  const call = await appCall(request, ctx);
  if (call instanceof NextResponse) return call;
  return withPrincipal((client) =>
    client.request(toolPath(call.name, "/hosting", { mode: call.mode })),
  );
}
