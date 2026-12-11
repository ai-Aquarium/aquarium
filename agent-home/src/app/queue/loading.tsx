import { MobileShell } from "@/components/MobileShell";
import { WorkQueueSkeleton } from "@/components/queue/WorkQueueSkeleton";
import { getT } from "@/i18n/server";

export default async function Loading() {
  const t = await getT("queue");
  return (
    <MobileShell title={t("title")} subtitle={t("subtitle")} wide>
      <WorkQueueSkeleton />
    </MobileShell>
  );
}
