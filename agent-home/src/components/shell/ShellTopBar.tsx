"use client";

import { createContext, useContext, useMemo, useState, type ReactNode } from "react";

import {
  hasPinnedTools,
  ProjectsView,
  ToolsView,
  TopBarStrips,
  TopBarView,
  usePinnedTools,
  useTopBarsOpen,
  type TopBarData,
} from "@/components/landing/topbar";
import { NeedsYouPanel, type NeedsYouFeed } from "@/components/landing/work";
import { needsYouCount, tallyOf } from "@/components/landing/work/NeedsYouPanel";
import { useProjectPins } from "@/components/projects/useProjectPins";
import { useSuggestedTasks } from "@/components/suggested-tasks/useSuggestedTasks";
import { useToolPins } from "@/components/tools/useToolPins";
import { Sheet } from "@/components/ui/Sheet";
import { useActivityFinished } from "@/components/ui/useActivityFinished";
import { useActivityRunning } from "@/components/ui/useActivityRunning";
import { useStatusSummary } from "@/components/ui/useStatusSummary";
import { useT } from "@/i18n";
import type { ProfileRole } from "@/lib/api/my-profiles";
import { useNeedsYou } from "@/lib/landing/needsYou";
import type { Role } from "@/types";

interface ShellTopBarState extends TopBarData {
  onOpenNeedsYou: () => void;
  bars: { open: boolean; onToggle: () => void };
  pinned: ReactNode;
  hasPinned: boolean;
}

const ShellTopBarContext = createContext<ShellTopBarState | null>(null);

function useShellTopBar(): ShellTopBarState {
  const state = useContext(ShellTopBarContext);
  if (!state) throw new Error("ShellTopBar needs a ShellTopBarProvider");
  return state;
}

/**
 * Data for the landing top bar on every inner page, shared by the menu row
 * (`ShellTopBar`, sticky) and the bars under it (`ShellTopBarStrips`, which
 * scroll with the page so they never cover sticky page controls). Those bars
 * start collapsed on inner pages; the ▾ tab under the logo expands them.
 */
export function ShellTopBarProvider({
  accountRole,
  hideProjectsPage = false,
  hideTools = false,
  children,
}: {
  accountRole?: Role | null;
  /** The role can't open `/projects`: keep the bar, drop its "Edit pins". */
  hideProjectsPage?: boolean;
  /** The role can't open Tools: no pinned Tools bar. */
  hideTools?: boolean;
  children: ReactNode;
}) {
  const status = useStatusSummary();
  const activity = useActivityRunning();
  const finished = useActivityFinished(activity.items);
  const needsYou = useNeedsYou();
  const suggested = useSuggestedTasks();
  const tally = tallyOf(needsYou);
  const [sheetOpen, setSheetOpen] = useState(false);
  const tn = useT("needsYou");
  const bars = useTopBarsOpen("inner");
  const projectPins = useProjectPins();
  const toolPins = useToolPins();
  const { tools, health: toolHealth } = usePinnedTools(toolPins.pins, !hideTools && toolPins.available);

  const showProjects = projectPins.available && projectPins.projects.length > 0;
  const showTools = !hideTools && toolPins.available && hasPinnedTools(tools, toolPins.pins);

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

  const state: ShellTopBarState = {
    status,
    activity,
    finished,
    needsYou: {
      count: needsYou.loading ? null : needsYouCount(needsYou.count, needsYou.items, suggested, tally),
      blocking: needsYou.bySeverity.blocking,
      items: needsYou.items,
      stale: needsYou.stale,
    },
    onOpenNeedsYou: () => {
      needsYou.markSeen();
      setSheetOpen(true);
    },
    bars,
    hasPinned: showProjects || showTools,
    pinned: (
      <>
        {showProjects ? <ProjectsView projects={projectPins.projects} editPins={!hideProjectsPage} /> : null}
        {showTools ? <ToolsView tools={tools} health={toolHealth} pins={toolPins.pins} /> : null}
      </>
    ),
  };

  return (
    <ShellTopBarContext.Provider value={state}>
      {children}
      {sheetOpen ? (
        <Sheet title={tn("heading")} component="NeedsYouSheet" onClose={() => setSheetOpen(false)}>
          <NeedsYouPanel feed={feed} canStart={accountRole !== "viewer"} suggested={suggested} tally={tally} />
        </Sheet>
      ) : null}
    </ShellTopBarContext.Provider>
  );
}

/**
 * The landing top menu row on every inner page: health pill, Needs-you badge
 * (with the tab-title count), account menu and the ▾/▴ tab for the bars below.
 * The badge opens the Needs-you list as a sheet, since inner pages have no
 * right-hand panel.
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
  const s = useShellTopBar();
  return (
    <TopBarView
      compact={compact}
      status={s.status}
      activity={s.activity}
      finished={s.finished}
      needsYou={s.needsYou}
      onOpenNeedsYou={s.onOpenNeedsYou}
      accountName={accountName}
      accountRole={accountRole}
      accountRoles={accountRoles}
      currentProfile={currentProfile}
      bars={s.bars}
      hasPinned={s.hasPinned}
      stripsOutside
    />
  );
}

/** Running, Finished and pinned bars (when expanded) plus the phone attention strip. */
export function ShellTopBarStrips({ compact = false }: { compact?: boolean }) {
  const s = useShellTopBar();
  return (
    <div data-component="ShellTopBarStrips" data-chat-chrome={compact ? "collapsible" : undefined}>
      <TopBarStrips
        activity={s.activity}
        finished={s.finished}
        needsYou={s.needsYou}
        onOpenNeedsYou={s.onOpenNeedsYou}
        compact={compact}
        open={s.bars.open}
        pinned={s.pinned}
      />
    </div>
  );
}
