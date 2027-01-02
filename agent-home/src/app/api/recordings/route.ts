/**
 * GET /api/recordings — the recordings library list (`from`, `to`, `lang`,
 * `source`, `q`, `starred`, `limit`, `offset` forwarded verbatim).
 * POST /api/recordings — start a live capture session (`{source,
 * language_hint?, title?}` → 201 `{id, status: "recording", started_at}`).
 *
 * Thin forwards of the Python recordings API under the bridged C1 principal —
 * the frozen contract in plans/2027-01-02-audio-archive-pipeline.md.
 */
import { NextResponse } from "next/server";

import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";

import { forwardRecording } from "./proxy";

export async function GET(req: Request): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  const client = await apiClientForRequest();
  const query = new URL(req.url).search;
  return forwardRecording(() => client.request(`/api/recordings${query}`));
}

export async function POST(req: Request): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  const body = (await req.json().catch(() => ({}))) as {
    source?: string;
    language_hint?: string;
    title?: string;
  };
  const client = await apiClientForRequest();
  return forwardRecording(
    () =>
      client.request("/api/recordings", {
        method: "POST",
        json: {
          source: body.source ?? "widget",
          ...(body.language_hint ? { language_hint: body.language_hint } : {}),
          ...(body.title ? { title: body.title } : {}),
        },
      }),
    { status: 201 },
  );
}
