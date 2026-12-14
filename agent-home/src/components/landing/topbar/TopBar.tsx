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
}: TopBarProps & TopBarData) {
  const build = buildInfo(status.summary);
  const barRef = useAutoFit<HTMLElement>();
  const name = brandName(useBranding().branding);
  const runningItems = activity.items.filter((i) => i.status === "running");
  const scheduled =
    activity.scheduled && (activity.scheduled.total > 0 || (activity.scheduled.paused ?? 0) > 0)
      ? activity.scheduled
      : null;
  return (
    <div data-component="TopBar" data-build-mismatch={build.buildMismatch || undefined}>
      <header
        ref={barRef}
        data-testid="top-bar-row"
        className="flex h-14 items-center gap-1.5 border-b border-[var(--color-border)] bg-[var(--color-bg)] px-2.5 sm:gap-3 sm:px-4 lg:gap-4"
      >
        <div data-component="brand" className="flex shrink-0 items-center gap-2">
          <Link href="/" aria-label={`${name} home`} data-action="home" className="flex items-center gap-2 rounded-[var(--radius-md)]">
            <BoxLogo size={24} />
            <span data-fit-hide="brand-label" className="max-w-[16rem] truncate text-sm font-semibold text-[var(--color-fg)]">
              {name}
            </span>
          </Link>
        </div>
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
      <RunningView
        items={activity.items}
        now={activity.now}
        stale={activity.stale}
        className={compact ? "hidden lg:flex" : "flex"}
      />
      {finished ? (
        <FinishedView items={finished.items} now={finished.now} stale={finished.stale} />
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
    </div>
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
