import { MobileShell } from "@/components/MobileShell";
import { SettingsView } from "@/components/settings/SettingsView";
import { apiClientForRequest, requirePrincipal } from "@/lib/auth/principal";
import type { AgentSettingsResponse, EntityGoal } from "@/types";

export const dynamic = "force-dynamic";

/**
 * Settings page. Client preferences (UI theme, tags) plus the entity goal and
 * the agent iteration limit.
 *
 * The entity goal is loaded here rather than in the client component: it is the
 * one piece of server state on this page, the principal is already resolved per
 * request, and a registry that is not configured should render as a sentence
 * rather than as a spinner that never resolves.
 */
export default async function Page() {
  const principal = await requirePrincipal();
  let entityGoal: EntityGoal | null = null;
  let agentSettings: AgentSettingsResponse | null = null;
  try {
    const client = await apiClientForRequest();
    const [goal, settings] = await Promise.allSettled([
      client.entityGoal(),
      client.agentSettings(),
    ]);
    if (goal.status === "fulfilled") entityGoal = goal.value.goal;
    if (settings.status === "fulfilled") agentSettings = settings.value;
  } catch {
    // No registry (or it is unreachable): each section says so.
  }
  return (
    <MobileShell title="Settings">
      <SettingsView
        entityGoal={entityGoal}
        entityGoalReadOnly={!principal.is_owner}
        agentSettings={agentSettings}
      />
    </MobileShell>
  );
}
