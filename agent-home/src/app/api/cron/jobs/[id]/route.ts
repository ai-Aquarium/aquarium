/**
 * /api/cron/jobs/[id] — read, update, or delete a scheduled cron job
 * (owner/admin only, matching the upstream `_ADMIN` gate).
 *
 * `?agent=` binds the client to the job's profile so the right `cron/jobs.json`
 * is read or mutated.
 */
import { NextResponse } from "next/server";

import { refuse, upstream } from "@/lib/api/admin-route";
import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";
import { canAdminister } from "@/lib/auth/roles";

function agentFrom(req: Request): string | undefined {
  return new URL(req.url).searchParams.get("agent")?.trim() || undefined;
}

export async function GET(
  req: Request,
  { params }: { params: Promise<{ id: string }> },
) {
  const principal = await getPrincipal();
  if (!principal || !canAdminister(principal)) return refuse(principal);
  const { id } = await params;
  const agent = agentFrom(req);
  const client = await apiClientForRequest(agent ? { profile: agent } : {});
  return upstream(() => client.cronJob(id));
}

export async function PUT(
  req: Request,
  { params }: { params: Promise<{ id: string }> },
) {
  const principal = await getPrincipal();
  if (!principal || !canAdminister(principal)) return refuse(principal);
  const { id } = await params;
  const body = (await req.json().catch(() => null)) as { updates?: Record<string, unknown> } | null;
  if (!body || typeof body.updates !== "object" || body.updates === null) {
    return NextResponse.json({ detail: "updates object is required" }, { status: 400 });
  }
  const agent = agentFrom(req);
  const client = await apiClientForRequest(agent ? { profile: agent } : {});
  return upstream(() => client.updateCronJob(id, body.updates!));
}

export async function DELETE(
  req: Request,
  { params }: { params: Promise<{ id: string }> },
) {
  const principal = await getPrincipal();
  if (!principal || !canAdminister(principal)) return refuse(principal);
  const { id } = await params;
  const agent = agentFrom(req);
  const client = await apiClientForRequest(agent ? { profile: agent } : {});
  return upstream(() => client.deleteCronJob(id));
}
