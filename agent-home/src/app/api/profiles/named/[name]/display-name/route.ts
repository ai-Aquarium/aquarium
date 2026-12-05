/** PUT /api/profiles/named/[name]/display-name — the label shown instead of a profile's name (owner/admin). */
import { BAD_JSON, readJsonBody, refuse, upstream } from "@/lib/api/admin-route";
import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";
import { canAdminister } from "@/lib/auth/roles";

type Ctx = { params: Promise<{ name: string }> };

export async function PUT(request: Request, ctx: Ctx) {
  const principal = await getPrincipal();
  if (!principal || !canAdminister(principal)) return refuse(principal);
  const { name } = await ctx.params;
  const body = await readJsonBody(request);
  if (!body) return BAD_JSON();
  const displayName = typeof body.display_name === "string" ? body.display_name : "";
  const client = await apiClientForRequest();
  return upstream(() => client.setProfileDisplayName(name, displayName));
}
