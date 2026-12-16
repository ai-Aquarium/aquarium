"use client";

import { ProjectsView, TopBarView } from "@/components/landing/topbar";
import { useProjectPins } from "@/components/projects/useProjectPins";
import { NeedsYouPanel, type NeedsYouFeed } from "@/components/landing/work";
import { needsYouCount, tallyOf } from "@/components/landing/work/NeedsYouPanel";
import { useSuggestedTasks } from "@/components/suggested-tasks/useSuggestedTasks";
import { Sheet } from "@/components/ui/Sheet";
import { useActivityFinished } from "@/components/ui/useActivityFinished";
import { useActivityRunning } from "@/components/ui/useActivityRunning";
import { useStatusSummary } from "@/components/ui/useStatusSummary";
import { useT } from "@/i18n";
import { useNeedsYou } from "@/lib/landing/needsYou";
import { useMemo, useState } from "react";
import type { ProfileRole } from "@/lib/api/my-profiles";
import type { Role } from "@/types";

/**
 * The landing top bar on every inner page: same health pill, Needs-you badge
 * (with the tab-title count), account menu and pinned Projects bar (not in
 * the phone chat layout, where the top bar folds away). The badge opens the Needs-you
 * list as a sheet, since inner pages have no right-hand panel.
 */
export function ShellTopBar({
  accountName,
  accountRole,
  accountRoles,
  currentProfile,
  compact = false,
}: {
  /** Phone chat layout: see `TopBarView`'s `compact`. */
  compact?: boolean;
  accountName?: string | null;
  accountRole?: Role | null;
  accountRoles?: ProfileRole[];
  currentProfile?: string;
}) {
  const status = useStatusSummary();
  const activity = useActivityRunning();
  const finished = useActivityFinished(activity.items);
  const needsYou = useNeedsYou();
  const suggested = useSuggestedTasks();
  const tally = tallyOf(needsYou);
  const [open, setOpen] = useState(false);
  const tn = useT("needsYou");
  const projectPins = useProjectPins();

  const feed: NeedsYouFeed = useMemo(
    () => ({
      items: needsYou.items,
      count: needsYou.count,
      newIds: new Set(needsYou.newIds),
      loaded: !needsYou.loading,
      stale: needsYou.stale,
      refresh: needsYou.refresh,
    }),
    [needsYou.items, needsYou.count, needsYou.newIds, needsYou.loading, needsYou.stale, needsYou.refresh],
  );

  return (
    <>
      <TopBarView
        compact={compact}
        status={status}
        activity={activity}
        finished={finished}
        needsYou={{
          count: needsYou.loading ? null : needsYouCount(needsYou.count, needsYou.items, suggested, tally),
          blocking: needsYou.bySeverity.blocking,
          items: needsYou.items,
          stale: needsYou.stale,
        }}
        onOpenNeedsYou={() => {
          needsYou.markSeen();
          setOpen(true);
        }}
        accountName={accountName}
        accountRole={accountRole}
        accountRoles={accountRoles}
        currentProfile={currentProfile}
      />
      {!compact && projectPins.available ? <ProjectsView projects={projectPins.projects} /> : null}
      {open ? (
        <Sheet title={tn("heading")} component="NeedsYouSheet" onClose={() => setOpen(false)}>
          <NeedsYouPanel feed={feed} canStart={accountRole !== "viewer"} suggested={suggested} tally={tally} />
        </Sheet>
      ) : null}
    </>
  );
}
