/**
 * POST /api/cron/jobs/[id]/trigger — trigger a cron job immediately ("Run now",
 * owner/admin only).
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
  const client = await apiClientForRequest(agent ? { profile: agent } : {});
  return upstream(() => client.triggerCronJob(id));
}
