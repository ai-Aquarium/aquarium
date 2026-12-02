/**
 * GET /api/memory/folder-links?project=<id|personal> — the caller's folder links.
 * POST /api/memory/folder-links — link a folder to a project or own memory (FG-40).
 * The Python API decides who may link what.
 */
import { NextResponse } from "next/server";

import { readBody, withPrincipal } from "@/app/api/projects/hermes-bridge";

export async function GET(req: Request): Promise<NextResponse> {
  const project = new URL(req.url).searchParams.get("project") ?? undefined;
  return withPrincipal((client) => client.folderLinks(project));
}

export async function POST(req: Request): Promise<NextResponse> {
  const body = await readBody(req);
  return withPrincipal((client) => client.createFolderLink(body));
}
