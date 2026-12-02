/** DELETE /api/memory/folder-links/:id — unlink; the documents stay (FG-40). */
import { NextResponse } from "next/server";

import { withPrincipal } from "@/app/api/projects/hermes-bridge";

export async function DELETE(
  _req: Request,
  { params }: { params: Promise<{ id: string }> },
): Promise<NextResponse> {
  const { id } = await params;
  return withPrincipal((client) => client.deleteFolderLink(id));
}
