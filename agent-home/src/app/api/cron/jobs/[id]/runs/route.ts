/**
 * /api/cron/jobs/[id]/runs — a scheduled job's last runs (time, result,
 * duration) for the Scheduled panel and Projects › Scheduled. Owner and
 * admin only, like the Python route (`_ADMIN`), which stays the authority.
 *
 * `?agent=` names the job's profile: the client is bound to it, so the run
 * history is read from that profile's `state.db`. (Not `?profile=`, which a
 * profile-bound client appends itself.)
 */
import { refuse, upstream } from "@/lib/api/admin-route";
import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";
import { canAdminister } from "@/lib/auth/roles";

const DEFAULT_LIMIT = 20;
const MAX_LIMIT = 100;

export async function GET(
  req: Request,
  { params }: { params: Promise<{ id: string }> },
) {
  const principal = await getPrincipal();
  if (!principal || !canAdminister(principal)) return refuse(principal);
  const { id } = await params;
  const query = new URL(req.url).searchParams;
  const agent = query.get("agent")?.trim() || undefined;
  const asked = Number.parseInt(query.get("limit") ?? "", 10);
  const limit = Number.isFinite(asked) ? Math.min(Math.max(asked, 1), MAX_LIMIT) : DEFAULT_LIMIT;
  const client = await apiClientForRequest(agent ? { profile: agent } : {});
  return upstream(() => client.cronJobRuns(id, limit));
}
