/** GET /api/memory/folder-links/sources — folders the caller could link (FG-40). */
import { NextResponse } from "next/server";

import { withPrincipal } from "@/app/api/projects/hermes-bridge";

export async function GET(): Promise<NextResponse> {
  return withPrincipal((client) => client.folderLinkSources());
}
