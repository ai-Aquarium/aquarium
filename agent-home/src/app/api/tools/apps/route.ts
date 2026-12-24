/** /api/tools/apps — GET: universal C2-scoped tool list across dev & prod (with health). */
import { NextResponse } from "next/server";

import { withPrincipal } from "@/app/api/projects/hermes-bridge";
import { datastoreMode } from "@/lib/env";

export async function GET(): Promise<NextResponse> {
  return withPrincipal((client) =>
    client.request(`/api/tools?mode=${datastoreMode()}&include=health`),
  );
}
