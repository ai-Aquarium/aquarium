import { MobileShell } from "@/components/MobileShell";
import { InfoTip } from "@/components/ui/InfoTip";
import { PageSkeleton } from "@/components/ui/PageSkeleton";
import { getT } from "@/i18n/server";

/**
 * Route-level loading UI for **Goal atlas** — the hero + three-column shell
 * shape paints while the payload read runs.
 */
export default async function Loading() {
  const t = await getT("goalAtlas");
  return (
    <MobileShell
      title={t("title")}
      subtitle={t("subtitle")}
      info={<InfoTip label={t("info")}>{t("infoBody")}</InfoTip>}
      wide
    >
      <PageSkeleton rows={5} label={t("loading")} />
    </MobileShell>
  );
}
