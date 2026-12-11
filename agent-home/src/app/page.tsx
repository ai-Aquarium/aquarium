import { MobileShell } from "@/components/MobileShell";
import { LandingClient } from "@/components/landing/LandingClient";
import type { ToolsPageData } from "@/components/tools/ToolsRegistry";
import { activeEnrolments, enrolmentRoles, type ProfileRole } from "@/lib/api/my-profiles";
import { accountName } from "@/lib/auth/account-name";
import { apiClientForRequest, requirePrincipal } from "@/lib/auth/principal";
import { readSession } from "@/lib/auth/session";
import { datastoreMode, storageConfigured } from "@/lib/env";
import type { ProfileSummary, Tool } from "@/types";

export const dynamic = "force-dynamic";

/**
 * The landing page (docs/design/landing-redesign): top bar, chats sidebar,
 * the centre composer, and the needs-you / background-work panel. The page
 * only reads what the first paint needs; every panel polls its own data and
 * keeps the last good copy, so one failing upstream never blanks the page.
 */
export default async function HomePage() {
  const principal = await requirePrincipal();
  const currentProfile = (await readSession())?.profile ?? "default";

  let profiles: ProfileSummary[] = [];
  let roles: ProfileRole[] = [];
  let tools: Tool[] = [];
  let toolHealth: ToolsPageData["health"] | undefined;
  let initialToolPins: string[] | null = null;
  try {
    const client = await apiClientForRequest();
    const mode = datastoreMode();
    const [mine, toolsRes, pinsRes] = await Promise.all([
      client.myProfiles().catch(() => null),
      client.request<ToolsPageData>(`/api/tools?mode=${mode}&include=health`).catch(() => null),
      client.request<{ pins?: string[] }>("/api/me/tool-pins").catch(() => null),
    ]);
    if (mine) {
      profiles = activeEnrolments(mine);
      roles = enrolmentRoles(mine);
    }
    if (toolsRes?.configured && Array.isArray(toolsRes.tools)) {
      tools = toolsRes.tools;
      toolHealth = toolsRes.health;
    }
    if (Array.isArray(pinsRes?.pins)) {
      initialToolPins = pinsRes.pins.filter((p): p is string => typeof p === "string");
    }
  } catch {
    // The composer still works with only the current profile.
  }

  return (
    <MobileShell title="Aquarium" bare>
      <LandingClient
        profiles={profiles}
        currentProfile={currentProfile}
        accountName={accountName(principal)}
        accountRole={principal.role ?? null}
        accountRoles={roles}
        storageEnabled={storageConfigured()}
        tools={tools}
        toolHealth={toolHealth}
        initialToolPins={initialToolPins}
      />
    </MobileShell>
  );
}
