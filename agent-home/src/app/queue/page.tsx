import { MobileShell } from "@/components/MobileShell";
import { WorkQueueView } from "@/components/queue/WorkQueueView";
import { InfoTip } from "@/components/ui/InfoTip";
import { getT } from "@/i18n/server";
import { apiClientForRequest, requirePrincipal } from "@/lib/auth/principal";
import { canAdminister } from "@/lib/auth/roles";
import type { WorkQueueRole, WorkQueueSnapshot } from "@/types";

// Live queue state — never cache across requests.
export const dynamic = "force-dynamic";

/**
 * Box-wide Work queue (`/queue`).
 *
 * Owners and admins get the full dashboard with per-resource capacity, priority,
 * and cancel controls. Members and viewers get the read-only view with other
 * people's titles redacted by the backend.
 */
export default async function Page() {
  const principal = await requirePrincipal();
  const isAdmin = canAdminister(principal);
  const viewerRole: WorkQueueRole = principal.is_owner
    ? "owner"
    : principal.role === "admin" || principal.role === "member" || principal.role === "viewer"
      ? principal.role
      : "viewer";

  let initialSnapshot: WorkQueueSnapshot | null = null;
  let initialError: string | null = null;
  try {
    const client = await apiClientForRequest();
    initialSnapshot = await client.workQueue();
  } catch (err) {
    initialError = err instanceof Error ? err.message : "Failed to load work queue";
  }

  const t = await getT("queue");
  const isReadOnly = !isAdmin || Boolean(initialSnapshot?.read_only);
  return (
    <MobileShell
      title={t("title")}
      subtitle={isReadOnly ? t("subtitleReadOnly") : t("subtitle")}
      back={isAdmin ? undefined : { href: "/", label: t("backHome") }}
      info={isAdmin ? <InfoTip label={t("infoLabel")}>{t("info")}</InfoTip> : undefined}
    >
      <WorkQueueView
        initialSnapshot={initialSnapshot}
        initialError={initialError}
        isAdmin={isAdmin}
        viewerId={principal.user_id}
        viewerName={principal.display}
        viewerRole={viewerRole}
      />
    </MobileShell>
  );
}
