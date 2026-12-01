/** GET /api/skills/hub/browse?q=&source=&offset=&limit= — one page of the skills hub. */
import { refuse, upstream } from "@/lib/api/admin-route";
import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";
import { profileFromUrl } from "@/lib/chat/profile";

const FORWARDED = ["q", "source", "offset", "limit"] as const;

export async function GET(request: Request) {
  // Browsing the hub is sign-in only (as in Python); installing needs `manage`.
  const principal = await getPrincipal();
  if (!principal) return refuse(principal);
  const incoming = new URL(request.url).searchParams;
  const params = new URLSearchParams();
  for (const key of FORWARDED) {
    const value = incoming.get(key)?.trim();
    if (value) params.set(key, value);
  }
  const client = await apiClientForRequest({ profile: profileFromUrl(request.url) });
  return upstream(() => client.skillHubBrowse(params));
}
