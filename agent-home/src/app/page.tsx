import { MobileShell } from "@/components/MobileShell";
import { LandingClient } from "@/components/landing/LandingClient";
import type { ToolsPageData } from "@/components/tools/ToolsRegistry";
import { activeEnrolments, enrolmentRoles, type ProfileRole } from "@/lib/api/my-profiles";
import { landingAgents } from "@/lib/aquarium/profile-creature";
import { accountName } from "@/lib/auth/account-name";
import { apiClientForRequest, requirePrincipal } from "@/lib/auth/principal";
import { readSession } from "@/lib/auth/session";
import { datastoreMode, storageConfigured } from "@/lib/env";
import type { ProfileSummary, ProjectPinsResponse, Tool } from "@/types";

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
  let initialToolPins: string[] | null = null;
  let initialProjectPins: ProjectPinsResponse | null = null;
  try {
    const client = await apiClientForRequest();
    const mode = datastoreMode();
    const [mine, pinsRes, projectPinsRes] = await Promise.all([
      client.myProfiles().catch(() => null),
      client.myToolPins().catch(() => null),
      client.myProjectPins().catch(() => null),
    ]);
    if (mine) {
      profiles = activeEnrolments(mine);
      roles = enrolmentRoles(mine);
    }
    if (Array.isArray(projectPinsRes?.pins)) {
      initialProjectPins = {
        pins: projectPinsRes.pins,
        projects: Array.isArray(projectPinsRes.projects) ? projectPinsRes.projects : [],
      };
    }
    if (Array.isArray(pinsRes?.pins)) {
      initialToolPins = pinsRes.pins.filter((p): p is string => typeof p === "string");
    }
    // Only fetch the local tools list when the user actually has pins, and
    // skip `include=health` so hosted-app probes never block Home's first paint.
    if (initialToolPins && initialToolPins.length > 0) {
      const toolsRes = await client
        .request<ToolsPageData>(`/api/tools?mode=${mode}`)
        .catch(() => null);
      if (toolsRes?.configured && Array.isArray(toolsRes.tools)) {
        tools = toolsRes.tools;
      }
    }
  } catch {
    // The composer still works with only the current profile.
  }

  return (
    <MobileShell title="Aquarium" bare>
      <LandingClient
        profiles={landingAgents(profiles, currentProfile)}
        currentProfile={currentProfile}
        accountName={accountName(principal)}
        accountRole={principal.role ?? null}
        accountRoles={roles}
        storageEnabled={storageConfigured()}
        tools={tools}
        initialToolPins={initialToolPins}
        initialProjectPins={initialProjectPins}
      />
    </MobileShell>
  );
}
