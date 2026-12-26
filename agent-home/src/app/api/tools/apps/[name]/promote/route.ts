/** /api/tools/apps/[name]/promote — POST {mode?}: make the app live (dev → prod) (FG-33 §7). */
import { NextResponse } from "next/server";

import { withPrincipal } from "@/app/api/projects/hermes-bridge";
import { appCall, toolPath, type AppCtx } from "@/app/api/tools/apps/bridge";

// Promotions may wait in the app-build work queue before running (matching HELPER_TIMEOUT_S).
export const maxDuration = 1800;

export async function POST(request: Request, ctx: AppCtx): Promise<NextResponse> {
  const call = await appCall(request, ctx);
  if (call instanceof NextResponse) return call;
  return withPrincipal((client) =>
    client.request(toolPath(call.name, "/promote"), {
      method: "POST",
      json: { mode: call.mode },
    }),
  );
}
