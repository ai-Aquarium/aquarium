/**
 * GET /api/agent-settings — the agent iteration budget, as settings shows it.
 * PATCH /api/agent-settings — the owner changing it.
 *
 * Forwards to the Python `/api/registry/agent-settings` under the bridged C1
 * principal. Authorisation and validation are *not* re-implemented here: the
 * Python layer refuses a non-owner write or an out-of-range value.
 */
import { NextResponse } from "next/server";

import { HermesApiError } from "@/lib/api/client";
import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";

function failure(err: unknown): NextResponse {
  if (err instanceof HermesApiError) {
    return NextResponse.json(
      { error: "api_error", detail: err.message },
      { status: err.status },
    );
  }
  return NextResponse.json(
    { error: "api_unreachable", detail: "The AI layer could not be reached." },
    { status: 502 },
  );
}

export async function GET(): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  try {
    const client = await apiClientForRequest();
    return NextResponse.json(await client.agentSettings());
  } catch (err) {
    return failure(err);
  }
}

export async function PATCH(req: Request): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  const body = (await req.json().catch(() => ({}))) as { max_turns?: unknown };
  if (typeof body.max_turns !== "number" || !Number.isInteger(body.max_turns)) {
    return NextResponse.json(
      { error: "invalid", detail: "max_turns must be a whole number" },
      { status: 400 },
    );
  }
  try {
    const client = await apiClientForRequest();
    return NextResponse.json(
      await client.updateAgentSettings({ max_turns: body.max_turns }),
    );
  } catch (err) {
    return failure(err);
  }
}
