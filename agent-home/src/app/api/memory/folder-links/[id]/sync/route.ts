/** POST /api/memory/folder-links/:id/sync — "Sync now" (FG-40). */
import { NextResponse } from "next/server";

import { withPrincipal } from "@/app/api/projects/hermes-bridge";

export async function POST(
  _req: Request,
  { params }: { params: Promise<{ id: string }> },
): Promise<NextResponse> {
  const { id } = await params;
  return withPrincipal((client) => client.syncFolderLink(id));
}
