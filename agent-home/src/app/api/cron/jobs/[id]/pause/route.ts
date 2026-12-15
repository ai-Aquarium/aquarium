/**
 * POST /api/cron/jobs/[id]/pause — pause a standalone cron job with an
 * optional reason (owner/admin only).
 */
import { refuse, upstream } from "@/lib/api/admin-route";
import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";
import { canAdminister } from "@/lib/auth/roles";

export async function POST(
  req: Request,
  { params }: { params: Promise<{ id: string }> },
) {
  const principal = await getPrincipal();
  if (!principal || !canAdminister(principal)) return refuse(principal);
  const { id } = await params;
  const agent = new URL(req.url).searchParams.get("agent")?.trim() || undefined;
  const body = (await req.json().catch(() => null)) as { reason?: string } | null;
  const reason = typeof body?.reason === "string" && body.reason.trim() ? body.reason.trim() : undefined;
  const client = await apiClientForRequest(agent ? { profile: agent } : {});
  return upstream(() => client.pauseCronJob(id, reason));
}
