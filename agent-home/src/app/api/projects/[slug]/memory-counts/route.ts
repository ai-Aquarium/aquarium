/**
 * GET /api/projects/:slug/memory-counts — how many memories and documents
 * are filed under the project, for the delete dialog (FG-39: a delete keeps
 * them, marked as from a deleted project).
 */
import { NextResponse } from "next/server";

import { withPrincipal } from "../../hermes-bridge";

export async function GET(
  _req: Request,
  { params }: { params: Promise<{ slug: string }> },
): Promise<NextResponse> {
  const { slug } = await params;
  return withPrincipal((client) => client.projectMemoryCounts(slug));
}
