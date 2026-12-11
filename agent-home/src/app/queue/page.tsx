import { redirect } from "next/navigation";

import { MobileShell } from "@/components/MobileShell";
import { WorkQueueView } from "@/components/queue/WorkQueueView";
import { InfoTip } from "@/components/ui/InfoTip";
import { getT } from "@/i18n/server";
import { apiClientForRequest, requirePrincipal } from "@/lib/auth/principal";
import { canAdminister } from "@/lib/auth/roles";
import type { WorkQueueSnapshot } from "@/types";

// Live queue state — never cache across requests.
export const dynamic = "force-dynamic";

/**
 * Box-wide Work queue (`/queue`, owner/admin only).
 *
 * Members and viewers are stopped in middleware (`ADMIN_ONLY_APP_IDS`) and
 * also redirected here as defense in depth.
 */
export default async function Page() {
  const principal = await requirePrincipal();
  if (!canAdminister(principal)) {
    redirect("/not-available");
  }

  let initialSnapshot: WorkQueueSnapshot | null = null;
  let initialError: string | null = null;
  try {
    const client = await apiClientForRequest();
    initialSnapshot = await client.workQueue();
  } catch (err) {
    initialError = err instanceof Error ? err.message : "Failed to load work queue";
  }

  const t = await getT("queue");
  return (
    <MobileShell
      title={t("title")}
      subtitle={t("subtitle")}
      info={<InfoTip label={t("infoLabel")}>{t("info")}</InfoTip>}
      wide
    >
      <WorkQueueView initialSnapshot={initialSnapshot} initialError={initialError} />
    </MobileShell>
  );
}
