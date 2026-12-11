/**
 * /api/activity/finished/dismiss — dismiss one finished item (chip × button).
 */
import { NextResponse } from "next/server";

import { readBody, withPrincipal } from "@/app/api/projects/hermes-bridge";
import type { FinishedItemKind } from "@/types";

const VALID_KINDS = new Set<FinishedItemKind>(["chat", "project_chat", "project_run"]);

export async function POST(req: Request): Promise<NextResponse> {
  const { kind, id } = await readBody(req);
  if (typeof kind !== "string" || !VALID_KINDS.has(kind as FinishedItemKind)) {
    return NextResponse.json({ error: "invalid_body", detail: "invalid kind" }, { status: 400 });
  }
  if (typeof id !== "string" || !id.trim()) {
    return NextResponse.json({ error: "invalid_body", detail: "id is required" }, { status: 400 });
  }
  return withPrincipal((client) => client.dismissFinished(kind as FinishedItemKind, id.trim()));
}
