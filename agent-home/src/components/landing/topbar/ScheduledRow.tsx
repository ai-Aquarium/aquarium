"use client";

import Link from "next/link";
import type { ReactNode } from "react";

import { ClockIcon, FolderIcon, GridIcon } from "@/components/ui/icons";
import { Pill } from "@/components/ui/Pill";
import { useT } from "@/i18n";
import type { ScheduledItem } from "@/types";

import { fmtNextRun, fmtPausedSince, isPausedScheduled, scheduledHref } from "./scheduledItems";

const OPEN_KEY: Record<ScheduledItem["kind"], string> = {
  project: "scheduled.openProject",
  card: "scheduled.openCard",
  job: "scheduled.openJob",
};

const KIND_ICON: Record<ScheduledItem["kind"], typeof ClockIcon> = {
  project: FolderIcon,
  card: GridIcon,
  job: ClockIcon,
};

const KIND_TONE: Record<ScheduledItem["kind"], string> = {
  project: "text-[var(--color-accent)]",
  card: "text-[var(--color-warn-text)]",
  job: "text-[var(--color-muted)]",
};

/** The small grey count next to a heading: "Scheduled [9]". */
export function CountBadge({ children }: { children: ReactNode }) {
  return (
    <span className="inline-flex min-w-5 items-center justify-center rounded-full bg-[var(--color-surface-2)] px-1.5 text-[11px] font-medium leading-[18px] tabular-nums text-[var(--color-muted)]">
      {children}
    </span>
  );
}

/** "every 15 min · default · Leo": how often, the profile, and the owner when named. */
export function scheduledDetails(item: ScheduledItem): string[] {
  return [item.schedule, item.profile, item.owner_name].filter((d): d is string => Boolean(d));
}

/**
 * One schedule in the top bar's list: kind icon, name (an "error" tag when
 * the job's last run failed), how often · profile · owner, and the next run
 * ("in 4m · 08:52"). The name links to the project, card or jobs list.
 */
export function ScheduledRow({
  item,
  now,
  onNavigate,
}: {
  item: ScheduledItem;
  now: number;
  onNavigate?: () => void;
}) {
  const t = useT("landing");
  const href = scheduledHref(item);
  const Icon = KIND_ICON[item.kind];
  const paused = isPausedScheduled(item);
  const nameClass = "min-w-0 truncate text-[13px] font-medium text-[var(--color-fg)]";
  return (
    <li
      data-component="ScheduledRow"
      data-kind={item.kind}
      data-id={item.id}
      data-state={paused ? "paused" : "active"}
      className={`flex items-center gap-2.5 border-t border-[var(--color-border)] px-3 py-2 first:border-t-0 hover:bg-[var(--color-surface-2)] ${
        paused ? "bg-[var(--color-attention-bg)]/30" : ""
      }`}
    >
      <Icon size={14} className={`shrink-0 ${paused ? "text-[var(--color-warn-text)]" : KIND_TONE[item.kind]}`} />
      <div className="min-w-0 flex-1">
        <div className="flex min-w-0 items-center gap-1.5">
          {href ? (
            <Link
              href={href}
              onClick={onNavigate}
              title={t(OPEN_KEY[item.kind], { name: item.name })}
              aria-label={t(OPEN_KEY[item.kind], { name: item.name })}
              className={`${nameClass} hover:text-[var(--color-accent)]`}
            >
              {item.name}
            </Link>
          ) : (
            <span className={nameClass}>{item.name}</span>
          )}
          {paused ? (
            <Pill small tone="warning">
              {t("scheduled.pausedBadge")}
            </Pill>
          ) : null}
          {item.last_status === "error" ? (
            <Pill small tone="danger">
              {t("scheduled.statusError")}
            </Pill>
          ) : null}
        </div>
        <p className="truncate text-xs text-[var(--color-muted)]">{scheduledDetails(item).join(" · ")}</p>
        {paused && item.paused_reason ? (
          <p
            data-testid="scheduled-paused-reason"
            title={item.paused_reason}
            className="truncate text-xs text-[var(--color-warn-text)]"
          >
            {item.paused_reason}
          </p>
        ) : null}
      </div>
      <span
        data-testid="scheduled-next"
        className={`shrink-0 text-xs font-medium tabular-nums ${
          paused ? "text-[var(--color-warn-text)]" : "text-[var(--color-fg)]"
        }`}
      >
        {paused ? fmtPausedSince(item.paused_at, t) : fmtNextRun(item.next_run_at, now, t)}
      </span>
    </li>
  );
}
