import { notFound } from "next/navigation";

import { MobileShell } from "@/components/MobileShell";
import { IncomingDetailView } from "@/components/inbox/IncomingDetailView";
import { apiClientForRequest, requirePrincipal } from "@/lib/auth/principal";
import { inboxBackHref } from "@/lib/inbox/backHref";
import type { IncomingDetail } from "@/types";

// The arrival is C2-scoped, so it is read per request under the live principal.
export const dynamic = "force-dynamic";

/**
 * `/inbox/:id` — one arrival in full.
 *
 * An upstream 404 covers both "no such item" and "not yours"; this page
 * renders the same not-found either way rather than confirming that somebody
 * else's message exists.
 */
export default async function Page({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams?: Promise<{ from?: string | string[]; profile?: string | string[] }>;
}) {
  const principal = await requirePrincipal();
  const { id } = await params;
  const sp = await searchParams;
  const rawProfile = Array.isArray(sp?.profile) ? sp.profile[0] : sp?.profile;
  const profile = rawProfile?.trim() || undefined;

  // The fetch is kept outside the JSX so a render error cannot be mistaken
  // for a missing item and turned into a 404.
  let item: IncomingDetail;
  try {
    const client = await apiClientForRequest({ profile });
    item = await client.incoming(id);
  } catch {
    notFound();
  }

  const backHref = inboxBackHref(sp?.from);
  return (
    <MobileShell
      title={
        item.subject?.trim() || item.sender_name?.trim() || item.sender_id?.trim() || "(untitled)"
      }
      back={{ href: backHref, label: backHref === "/" ? "Home" : "Inbox" }}
    >
      <IncomingDetailView
        item={item}
        canChangeAttention={item.owner_user_id === principal.user_id}
        canStartTasks={principal.role !== "viewer"}
      />
    </MobileShell>
  );
}
