/**
 * POST /api/projects/:slug/duplicate — start a new project from this one:
 * same playbook, guidance, outputs, members and tools, but none of its runs,
 * cards, chat or input files. An optional `name` names the copy. The new
 * row comes back so the UI can open it.
 */
import { NextResponse } from "next/server";

import { readBody, withPrincipal } from "../../hermes-bridge";

export async function POST(
  req: Request,
  { params }: { params: Promise<{ slug: string }> },
): Promise<NextResponse> {
  const { slug } = await params;
  const body = await readBody(req);
  const name = String(body.name ?? "").trim();
  return withPrincipal((client) =>
    client.duplicateProject(slug, name || undefined),
  );
}
