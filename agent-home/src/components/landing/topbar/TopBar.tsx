"use client";

import Link from "next/link";
import type { ReactNode } from "react";

import { ViewingBanner, ViewingChip } from "@/components/access/ViewingChip";
import { AquariumMark } from "@/components/brand/AquariumMark";
import { BoxLogo } from "@/components/brand/BoxLogo";
import { useBranding } from "@/components/brand/BrandingProvider";
import { buildInfo, useStatusSummary, type StatusSummaryState } from "@/components/ui/useStatusSummary";
import { useActivityFinished, type ActivityFinishedState } from "@/components/ui/useActivityFinished";
import { useActivityRunning, type ActivityRunningState } from "@/components/ui/useActivityRunning";
import type { ProfileRole } from "@/lib/api/my-profiles";
import { brandName } from "@/lib/branding/branding";
import type { Role } from "@/types";
import type { NeedsYouEntry } from "@/types/landing";

import { AccountMenu } from "./AccountMenu";
import { ActivityPill } from "./ActivityPill";
import { AttentionBanner } from "./AttentionBanner";
import { AttentionStrip } from "./AttentionStrip";
import { CoralMenuButton } from "./CoralMenuButton";
import { FinishedView } from "./FinishedView";
import { HealthPill } from "./HealthPill";
import { RunningView } from "./RunningView";
import { ScheduledButton } from "./ScheduledButton";
import { NeedsYouBadge } from "./NeedsYouBadge";
import { useNeedsYou } from "./useNeedsYou";
import { useAutoFit } from "./autoFit";

export interface TopBarProps {
  /** Scroll to / open the Needs-you panel (desktop) or list (mobile). */
  onOpenNeedsYou?: () => void;
  /** Account control; defaults to the avatar menu with sign-out. */
  account?: ReactNode;
  accountName?: string | null;
  accountRole?: Role | null;
  accountRoles?: ProfileRole[];
  currentProfile?: string;
  /**
   * Phones on the chat page: the running strip becomes a pill in the bar, the
   * attention card folds into the bell (one line only for a blocking item),
   * and the bar carries the Coral menu button in place of the floating one.
   */
  compact?: boolean;
  /**
   * The small ▴/▾ tab under the logo that shows or hides the Running,
   * Finished and pinned bars. Omitted: the bars always show and there is no tab.
   */
  bars?: { open: boolean; onToggle: () => void };
  /** Pinned Projects / Tools bars, shown after Finished. */
  pinned?: ReactNode;
  /** Whether `pinned` has a bar to show; with Running and Finished, decides the tab. */
  hasPinned?: boolean;
  /** Leave the bars below the header to a separate `TopBarStrips` (inner pages). */
  stripsOutside?: boolean;
}

export interface TopBarData {
  status: StatusSummaryState;
  activity: ActivityRunningState;
  finished?: ActivityFinishedState;
  needsYou: {
    count: number | null;
    blocking: number;
    items: NeedsYouEntry[];
    stale: boolean;
  };
}

/**
 * Presentational top bar (Figma `top-bar` 5:3 desktop, 6:91 + activity strip
 * 6:107 + attention banner 6:116 on mobile). Data comes from `TopBar`.
 */
export function TopBarView({
  status,
  activity,
  finished,
  needsYou,
  onOpenNeedsYou,
  account,
  accountName,
  accountRole,
  accountRoles,
  currentProfile,
  compact = false,
  bars,
  pinned,
  hasPinned = false,
  stripsOutside = false,
}: TopBarProps & TopBarData) {
  const build = buildInfo(status.summary);
  const barRef = useAutoFit<HTMLElement>();
  const name = brandName(useBranding().branding);
  const runningItems = activity.items.filter((i) => i.status === "running");
  const scheduled =
    activity.scheduled && (activity.scheduled.total > 0 || (activity.scheduled.paused ?? 0) > 0)
      ? activity.scheduled
      : null;
  const hasBars = hasTopBars(activity, finished, hasPinned);
  // Phone chat shows running work as a pill in the bar, not as a strip.
  const runningOnly = compact && !hasPinned && (finished?.items.length ?? 0) === 0;
  return (
    <div data-component="TopBar" data-build-mismatch={build.buildMismatch || undefined}>
      <header
        ref={barRef}
        data-testid="top-bar-row"
        className="relative flex h-14 items-center gap-1.5 border-b border-[var(--color-border)] bg-[var(--color-bg)] px-2.5 sm:gap-3 sm:px-4 lg:gap-4"
      >
        <div data-component="brand" className="flex shrink-0 items-center gap-2">
          <Link href="/" aria-label={`${name} home`} data-action="home" className="flex items-center gap-2 rounded-[var(--radius-md)]">
            <BoxLogo size={24} />
            <span data-fit-hide="brand-label" className="max-w-[16rem] truncate text-sm font-semibold text-[var(--color-fg)]">
              {name}
            </span>
          </Link>
        </div>
        {bars && hasBars ? (
          <button
            type="button"
            data-action="toggle-top-bars"
            data-appmcp-hint="Show or hide the Running, Finished and pinned bars"
            aria-expanded={bars.open}
            aria-label={bars.open ? "Hide running, finished and pinned bars" : "Show running, finished and pinned bars"}
            title={bars.open ? "Hide running, finished and pinned bars" : "Show running, finished and pinned bars"}
            onClick={bars.onToggle}
            className={`absolute bottom-0 left-[calc(0.625rem+2px)] z-10 ${runningOnly ? "hidden lg:inline-flex" : "inline-flex"} h-3.5 w-5 translate-y-1/2 items-center justify-center rounded-full border border-[var(--color-border)] bg-[var(--color-surface)] text-[8px] leading-none text-[var(--color-muted)] hover:bg-[var(--color-surface-2)] hover:text-[var(--color-fg)] sm:left-[calc(1rem+2px)]`}
          >
            <span aria-hidden="true">{bars.open ? "▴" : "▾"}</span>
          </button>
        ) : null}
        <div data-fit-hide="health" className="hidden min-w-0 lg:flex">
          <HealthPill variant="bar" status={status} activity={activity} />
        </div>
        <div data-fit-show="health" className="hidden shrink-0 items-center">
          <HealthPill variant="compact" status={status} activity={activity} />
        </div>
        {scheduled ? (
          <div className="hidden shrink-0 lg:flex">
            <ScheduledButton summary={scheduled} now={activity.now} loaded={activity.loaded} stale={activity.stale} onRetry={activity.refresh} />
          </div>
        ) : null}
        <div aria-hidden className="flex-1" />
        <Link
          href="/aquarium"
          data-action="open-aquarium"
          aria-label="Open the Aquarium dashboard"
          title="Open the Aquarium dashboard"
          className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-[var(--radius-full)] border border-[var(--color-border)] bg-[var(--color-surface)] px-2 text-[13px] font-medium text-[var(--color-fg)] hover:bg-[var(--color-surface-2)] sm:px-3"
        >
          <AquariumMark size={16} title="" />
          <span aria-hidden="true" data-fit-hide="aquarium-label" className="hidden whitespace-nowrap sm:inline">
            Aquarium dashboard
          </span>
        </Link>
        <ViewingChip compact={compact} />
        <div className="flex shrink-0 items-center gap-1.5 sm:gap-2 lg:hidden">
          {compact ? <ActivityPill items={runningItems} now={activity.now} stale={activity.stale} /> : null}
          {scheduled ? <ScheduledButton compact summary={scheduled} now={activity.now} loaded={activity.loaded} stale={activity.stale} onRetry={activity.refresh} /> : null}
          <HealthPill variant="compact" status={status} activity={activity} />
          <NeedsYouBadge compact count={needsYou.count} stale={needsYou.stale} onOpen={onOpenNeedsYou} />
          {compact ? <CoralMenuButton /> : null}
        </div>
        <div className="hidden shrink-0 lg:flex">
          <NeedsYouBadge count={needsYou.count} stale={needsYou.stale} onOpen={onOpenNeedsYou} />
        </div>
        {account ?? (
          <AccountMenu name={accountName} role={accountRole} roles={accountRoles} currentProfile={currentProfile} />
        )}
      </header>
      <ViewingBanner />
      {stripsOutside ? null : (
        <TopBarStrips
          activity={activity}
          finished={finished}
          needsYou={needsYou}
          onOpenNeedsYou={onOpenNeedsYou}
          compact={compact}
          open={bars?.open ?? true}
          pinned={pinned}
        />
      )}
    </div>
  );
}

/** Whether any bar under the header (Running, Finished, pinned) has something to show. */
export function hasTopBars(
  activity: ActivityRunningState,
  finished: ActivityFinishedState | undefined,
  hasPinned: boolean,
): boolean {
  return hasPinned || activity.items.some((i) => i.status === "running") || (finished?.items.length ?? 0) > 0;
}

/**
 * The bars under the top bar: Running, Finished and the pinned bars while
 * `open` (each hides itself when empty), then the phone attention strip.
 */
export function TopBarStrips({
  activity,
  finished,
  needsYou,
  onOpenNeedsYou,
  compact = false,
  open = true,
  pinned,
}: Pick<TopBarData, "activity" | "finished" | "needsYou"> & {
  onOpenNeedsYou?: () => void;
  compact?: boolean;
  open?: boolean;
  pinned?: ReactNode;
}) {
  return (
    <>
      {open ? (
        <>
          <RunningView
            items={activity.items}
            now={activity.now}
            stale={activity.stale}
            className={compact ? "hidden lg:flex" : "flex"}
          />
          {finished ? (
            <FinishedView items={finished.items} now={finished.now} stale={finished.stale} />
          ) : null}
          {pinned}
        </>
      ) : null}
      {compact ? (
        <AttentionStrip
          items={needsYou.items}
          blocking={needsYou.blocking}
          onOpen={onOpenNeedsYou}
          className="lg:hidden"
        />
      ) : (
        <AttentionBanner
          items={needsYou.items}
          count={needsYou.count}
          blocking={needsYou.blocking}
          onSeeAll={onOpenNeedsYou}
          now={activity.now}
          className="lg:hidden"
        />
      )}
    </>
  );
}

/**
 * The landing top bar: Aquarium mark, health pill (every StatusStrip
 * reading), Needs-you badge, account menu; on desktop the running strip with
 * the Scheduled button, on mobile the one-line activity strip and the amber
 * attention banner. Reuses the shared status / activity hooks, so their
 * caches are shared across pages.
 */
export function TopBar(props: TopBarProps) {
  const status = useStatusSummary();
  const activity = useActivityRunning();
  const finished = useActivityFinished(activity.items);
  const needsYou = useNeedsYou();
  return <TopBarView {...props} status={status} activity={activity} finished={finished} needsYou={needsYou} />;
}
