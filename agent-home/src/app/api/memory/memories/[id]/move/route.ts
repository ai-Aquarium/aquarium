/**
 * POST /api/memory/memories/:id/move — move the caller's own memory into a
 * project (`{ to: "project", project }`) or back to personal
 * (`{ to: "personal" }`), FG-39. Forwards to the Python API
 * `POST /api/memory/explorer/memories/{id}/move`, which only lets the
 * memory's writer move it.
 */
import { NextResponse } from "next/server";

import { readBody, withPrincipal } from "@/app/api/projects/hermes-bridge";

export async function POST(
  req: Request,
  { params }: { params: Promise<{ id: string }> },
): Promise<NextResponse> {
  const { id } = await params;
  const body = await readBody(req);
  if (body.to === "personal") {
    return withPrincipal((client) => client.moveMemory(id, { to: "personal" }));
  }
  if (body.to === "project" && typeof body.project === "string" && body.project) {
    const project = body.project;
    return withPrincipal((client) => client.moveMemory(id, { to: "project", project }));
  }
  return NextResponse.json(
    { error: "invalid_request", detail: "Choose personal or a project." },
    { status: 400 },
  );
}
