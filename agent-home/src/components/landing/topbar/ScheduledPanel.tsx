"use client";

import Link from "next/link";

import { secondaryButtonClass } from "@/components/ui/Sheet";
import { AlertIcon, ArrowRightIcon, ClockIcon, InfoIcon, LoaderIcon } from "@/components/ui/icons";
import { useT } from "@/i18n";
import type { ScheduledSummary } from "@/types";

import { CountBadge, ScheduledRow } from "./ScheduledRow";
import { groupScheduled, SCHEDULED_HREF, SCHEDULED_JOBS_HREF } from "./scheduledItems";

/** What the panel shows: before the first read, a failed read, or the list. */
export function scheduledPanelState(
  summary: ScheduledSummary | null,
  loaded: boolean,
): "loading" | "error" | "counts" | "empty" | "list" {
  if (!summary) return loaded ? "error" : "loading";
  if (summary.items === undefined) return "counts";
  return summary.items.length ? "list" : "empty";
}

/**
 * What the Scheduled count is made of, grouped Projects / Cards / Jobs and
 * soonest first. Without `items` (an API that only counts) it shows the
 * counts; the footer always leads to Projects › Scheduled.
 */
export function ScheduledPanelBody({
  summary,
  now,
  compact = false,
  loaded = true,
  stale = false,
  onNavigate,
  onRetry,
  countsLine,
}: {
  summary: ScheduledSummary | null;
  now: number;
  compact?: boolean;
  loaded?: boolean;
  stale?: boolean;
  onNavigate?: () => void;
  onRetry?: () => void;
  /** "3 projects · 2 cards · …" — shown when the API sends no items. */
  countsLine: string;
}) {
  const t = useT("landing");
  const state = scheduledPanelState(summary, loaded);
  if (state === "loading") {
    return (
      <div data-state="loading" className="flex flex-col gap-2 p-3">
        <p
          role="status"
          className="inline-flex w-fit items-center gap-2 rounded-full border border-[var(--color-accent)]/60 bg-[var(--color-accent)]/10 px-3 py-1 text-xs text-[var(--color-accent)]"
        >
          <LoaderIcon size={12} className="animate-spin" />
          {t("scheduled.loading")}
        </p>
        {[0, 1, 2].map((i) => (
          <div key={i} aria-hidden="true" className="h-10 animate-pulse rounded-[var(--radius-md)] bg-[var(--color-surface-2)]" />
        ))}
      </div>
    );
  }
  if (state === "error") {
    return (
        <div data-state="error" role="alert" className="flex flex-col items-center gap-2 px-6 py-6 text-center">
          <AlertIcon size={22} className="text-[var(--color-warn-text)]" />
          <p className="text-sm font-semibold text-[var(--color-fg)]">{t("scheduled.errorTitle")}</p>
          <p className="text-xs text-[var(--color-muted)]">{t("scheduled.errorBody")}</p>
          {onRetry ? (
            <button
              type="button"
              data-appmcp-hint="Reads what is scheduled again"
              onClick={onRetry}
              className={`${secondaryButtonClass} mt-1`}
            >
              {t("scheduled.retry")}
            </button>
          ) : null}
        </div>
    );
  }
  if (!summary) return null;
  const items = summary.items;
  return (
    <div data-state={state} className="flex flex-col">
      {stale ? (
        <p role="status" className="flex items-center gap-2 bg-[var(--color-attention-bg)] px-3 py-1.5 text-xs text-[var(--color-warn-text)]">
          <AlertIcon size={12} />
          {t("scheduled.stale")}
        </p>
      ) : null}
      {summary.items_truncated && items ? (
        <p
          data-testid="scheduled-truncated"
          className="flex items-center gap-2 bg-[var(--color-accent)]/10 px-3 py-1.5 text-xs text-[var(--color-fg)]"
        >
          <InfoIcon size={12} className="text-[var(--color-accent)]" />
          {t("scheduled.truncated", {
            shown: items.length,
            total: Math.max(summary.total + (summary.paused ?? 0), items.length),
          })}
        </p>
      ) : null}
      {state === "counts" ? (
        <div className="flex flex-col gap-1 px-3 py-3 text-sm">
          <p className="text-[var(--color-fg)]">{countsLine}</p>
          <p className="text-xs text-[var(--color-muted)]">{t("scheduled.countsOnly")}</p>
        </div>
      ) : state === "empty" ? (
        <div className="flex flex-col items-center gap-2 px-6 py-6 text-center">
          <ClockIcon size={22} className="text-[var(--color-muted)]" />
          <p className="text-sm font-semibold text-[var(--color-fg)]">{t("scheduled.emptyTitle")}</p>
          <p className="text-xs text-[var(--color-muted)]">{t("scheduled.emptyBody")}</p>
        </div>
      ) : (
        groupScheduled(items ?? []).map((g) => (
          <section
            key={g.kind}
            data-group={g.kind}
            aria-labelledby={`scheduled-group-${g.kind}`}
            className={
              g.kind === "paused"
                ? "border-t border-[var(--color-warn-text)]/35 bg-[var(--color-attention-bg)]/45"
                : ""
            }
          >
            <h3
              id={`scheduled-group-${g.kind}`}
              aria-label={`${t(g.labelKey)} (${g.items.length})`}
              className={`flex items-center gap-1.5 px-3 py-1.5 text-[10px] font-semibold uppercase tracking-[0.08em] ${
                g.kind === "paused"
                  ? "text-[var(--color-warn-text)]"
                  : "border-y border-[var(--color-border)] bg-[var(--color-surface)] text-[var(--color-muted)]"
              }`}
            >
              {t(g.labelKey)}{" "}
              {g.kind === "paused" ? (
                <span className="inline-flex min-w-5 items-center justify-center rounded-full bg-[var(--color-warn-text)] px-1.5 text-[11px] font-semibold leading-[18px] tabular-nums text-[var(--color-bg)]">
                  {g.items.length}
                </span>
              ) : (
                <CountBadge>{g.items.length}</CountBadge>
              )}
            </h3>
            <ul className="flex flex-col">
              {g.items.map((item) => (
                <ScheduledRow
                  key={`${item.kind}:${item.id}`}
                  item={item}
                  now={now}
                  compact={compact}
                  onNavigate={onNavigate}
                  onResumed={onRetry}
                />
              ))}
            </ul>
          </section>
        ))
      )}
    </div>
  );
}

/** "Projects › Scheduled" and "All jobs →". */
export function ScheduledPanelFooter({ onNavigate }: { onNavigate?: () => void }) {
  const t = useT("landing");
  const linkClass =
    "inline-flex min-h-8 items-center gap-1 rounded-[var(--radius-sm)] px-2 text-xs font-medium text-[var(--color-accent)] hover:bg-[var(--color-surface-2)]";
  return (
    <div className="flex w-full items-center justify-between gap-2">
      <Link
        href={SCHEDULED_HREF}
        onClick={onNavigate}
        data-action="scheduled-projects"
        data-appmcp-hint="Opens Projects filtered to the scheduled ones, with the standalone jobs below"
        className={linkClass}
      >
        {t("scheduled.footerProjects")}
      </Link>
      <Link
        href={SCHEDULED_JOBS_HREF}
        onClick={onNavigate}
        data-action="scheduled-jobs"
        data-appmcp-hint="Opens the list of scheduled jobs that are not in a project"
        className={linkClass}
      >
        {t("scheduled.footerJobs")}
        <ArrowRightIcon size={12} />
      </Link>
    </div>
  );
}
