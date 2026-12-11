"use client";

import Link from "next/link";
import type { ReactNode } from "react";

import { NeedsYouPanel, type SuggestedTally } from "./NeedsYouPanel";
import { WorkPanel } from "./WorkPanel";
import { FolderIcon } from "@/components/ui/icons";
import type { ActivityRunningState } from "@/components/ui/useActivityRunning";
import type { NeedsYouFeed } from "./useNeedsYouFeed";
import type { UseSuggestedTasks } from "@/components/suggested-tasks/useSuggestedTasks";

/**
 * The landing page's right panel (Figma `work-panel`, desktop `5:2`):
 * optional agent picker at top, Needs you below, Working in the background,
 * Open Projects at the foot. Drop it into `LandingLayout`'s `aside`. `activity`
 * is the page's own `useActivityRunning()` read, shared with the top bar.
 */
export function LandingWorkPanel({
  needsYou,
  activity,
  canStart = true,
  suggested,
  tally,
  agentPicker,
  profile,
  countSuffix,
}: {
  /** The page's server-side suggested-task count, shared with the badge. */
  tally?: SuggestedTally | null;
  /** The page's suggested-task read, shared with the top-bar badge. */
  suggested?: UseSuggestedTasks;
  needsYou?: NeedsYouFeed;
  /** Viewers see suggested tasks but cannot start one. */
  canStart?: boolean;
  activity?: Pick<ActivityRunningState, "items" | "loaded" | "stale">;
  /** Compact one-agent selector shown above the NEEDS YOU heading. */
  agentPicker?: ReactNode;
  /** Target profile for Needs you / suggested-task actions. */
  profile?: string;
  /** Optional muted context beside the Needs you count (e.g. "of 584"). */
  countSuffix?: string;
}) {
  return (
    <div data-component="LandingWorkPanel" className="flex h-full min-h-0 flex-col gap-2">
      {agentPicker}
      <NeedsYouPanel
        feed={needsYou}
        canStart={canStart}
        profile={profile}
        countSuffix={countSuffix}
        suggested={suggested}
        tally={tally}
      />
      <div aria-hidden className="h-3 shrink-0" />
      <WorkPanel activity={activity} />
      <div className="mt-auto pt-4">
        <Link
          href="/projects"
          data-action="open-projects"
          className="flex min-h-9 w-full items-center justify-center gap-2 rounded-[var(--radius-lg)] border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 py-2 text-[13px] font-medium leading-[18px] text-[var(--color-fg)] hover:brightness-110"
        >
          <FolderIcon size={16} />
          Open Projects
        </Link>
      </div>
    </div>
  );
}
