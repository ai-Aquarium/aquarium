/**
 * GET /api/tools/apps/[name]/hosting/deployments — read-only live provider
 * deployments for an adopted external solution.
 */
import { NextResponse } from "next/server";

import { withPrincipal } from "@/app/api/projects/hermes-bridge";
import { appCall, toolPath, type AppCtx } from "@/app/api/tools/apps/bridge";

export async function GET(request: Request, ctx: AppCtx): Promise<NextResponse> {
  const call = await appCall(request, ctx);
  if (call instanceof NextResponse) return call;
  const sp = new URL(request.url).searchParams;
  const component = sp.get("component") ?? undefined;
  const limit = sp.get("limit") ?? undefined;
  return withPrincipal((client) =>
    client.request(
      toolPath(call.name, "/hosting/deployments", {
        mode: call.mode,
        component,
        limit,
      }),
    ),
  );
}
