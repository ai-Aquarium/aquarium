import { notFound } from "next/navigation";

import { AtlasClient } from "@/components/atlas/AtlasClient";
import { MobileShell } from "@/components/MobileShell";
import { LoadError } from "@/components/system/LoadError";
import { InfoTip } from "@/components/ui/InfoTip";
import { getT } from "@/i18n/server";
import { HermesApiError } from "@/lib/api/client";
import { apiClientForRequest, requirePrincipal } from "@/lib/auth/principal";
import type { GoalAtlasPayload } from "@/types";

// Reads the live principal + the atlas payload per request — never at build
// time.
export const dynamic = "force-dynamic";

/**
 * Goal Atlas (plans/2026-12-01-goal-atlas-correlation-ui.md, v7 — one goal at
 * a time): the page shell — hero metrics, the GOAL HIERARCHY navigator, the
 * ATLAS panel, NEEDS YOUR DECISION and the rails — wired to PR2's
 * `getGoalAtlas`. `?agent=<profile>` scopes the payload's edges to one
 * profile's contribution (the v5 Agent filter).
 *
 * A 404 upstream means a missing *or unreadable* goal (C2) — it renders
 * Next's own not-found, never a load error that would confirm existence.
 */
export default async function Page({
  params,
  searchParams,
}: {
  params: Promise<{ goalId: string }>;
  searchParams?: Promise<Record<string, string | string[] | undefined>>;
}) {
  await requirePrincipal();
  const { goalId } = await params;
  const query = (await searchParams) ?? {};
  const rawAgent = query.agent;
  const agent = (Array.isArray(rawAgent) ? rawAgent[0] : rawAgent)?.trim() || null;
  const t = await getT("goalAtlas");

  let payload: GoalAtlasPayload | null = null;
  let error: string | null = null;
  try {
    const client = await apiClientForRequest();
    payload = await client.getGoalAtlas(goalId, agent ? { agent } : {});
  } catch (err) {
    if (err instanceof HermesApiError && err.status === 404) notFound();
    error = err instanceof Error ? err.message : "Failed to load the goal atlas";
  }

  if (!payload) {
    return (
      <MobileShell
        title={t("title")}
        subtitle={t("subtitle")}
        info={<InfoTip label={t("info")}>{t("infoBody")}</InfoTip>}
        wide
      >
        <LoadError component="GoalAtlasError" title={t("loadError")} details={error} />
      </MobileShell>
    );
  }
  return (
    <MobileShell
      title={t("title")}
      subtitle={t("subtitle")}
      info={<InfoTip label={t("info")}>{t("infoBody")}</InfoTip>}
      wide
      titleSrOnly
    >
      <AtlasClient payload={payload} agent={agent} />
    </MobileShell>
  );
}
