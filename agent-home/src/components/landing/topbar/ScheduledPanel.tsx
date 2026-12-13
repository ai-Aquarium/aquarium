"use client";

import Link from "next/link";

import { InlineAlert } from "@/components/ui/InlineAlert";
import { useT } from "@/i18n";
import type { ScheduledSummary } from "@/types";

import { ScheduledRow } from "./ScheduledRow";
import { groupScheduled, SCHEDULED_HREF, SCHEDULED_JOBS_HREF } from "./scheduledItems";

/**
 * What the Scheduled count is made of, grouped Projects / Cards / Jobs and
 * soonest first. Without `items` (an API that only counts) it shows the
 * counts; the footer always leads to Projects › Scheduled.
 */
export function ScheduledPanelBody({
  summary,
  now,
  loaded = true,
  stale = false,
  onNavigate,
  countsLine,
}: {
  summary: ScheduledSummary | null;
  now: number;
  loaded?: boolean;
  stale?: boolean;
  onNavigate?: () => void;
  /** "3 projects · 2 cards · …" — shown when the API sends no items. */
  countsLine: string;
}) {
  const t = useT("landing");
  if (!loaded && !summary) {
    return (
      <p data-state="loading" role="status" className="px-2 py-4 text-sm text-[var(--color-muted)]">
        {t("scheduled.loading")}
      </p>
    );
  }
  if (!summary) {
    return (
      <div data-state="error" className="p-2">
        <InlineAlert tone="danger">{t("scheduled.error")}</InlineAlert>
      </div>
    );
  }
  const items = summary.items;
  const groups = items ? groupScheduled(items) : [];
  return (
    <div data-state={items === undefined ? "counts" : groups.length ? "list" : "empty"} className="flex flex-col gap-2">
      {stale ? (
        <div className="px-2">
          <InlineAlert tone="warn">{t("scheduled.stale")}</InlineAlert>
        </div>
      ) : null}
      {items === undefined ? (
        <div className="flex flex-col gap-1 px-2 py-2 text-sm">
          <p className="text-[var(--color-fg)]">{countsLine}</p>
          <p className="text-xs text-[var(--color-muted)]">{t("scheduled.countsOnly")}</p>
        </div>
      ) : groups.length === 0 ? (
        <p className="px-2 py-4 text-sm text-[var(--color-muted)]">{t("scheduled.empty")}</p>
      ) : (
        groups.map((g) => (
          <section key={g.kind} data-group={g.kind} aria-labelledby={`scheduled-group-${g.kind}`}>
            <h3
              id={`scheduled-group-${g.kind}`}
              className="px-2 pb-1 pt-1 text-[11px] font-semibold uppercase tracking-[0.06em] text-[var(--color-muted)]"
            >
              {t(g.labelKey)} <span className="tabular-nums">{g.items.length}</span>
            </h3>
            <ul className="flex flex-col">
              {g.items.map((item) => (
                <ScheduledRow key={`${item.kind}:${item.id}`} item={item} now={now} onNavigate={onNavigate} />
              ))}
            </ul>
          </section>
        ))
      )}
      {summary.items_truncated && items ? (
        <p data-testid="scheduled-truncated" className="px-2 text-xs text-[var(--color-muted)]">
          {t("scheduled.truncated", { count: items.length })}
        </p>
      ) : null}
    </div>
  );
}

/** "Projects › Scheduled" and, when jobs count, "All jobs →". */
export function ScheduledPanelFooter({
  summary,
  onNavigate,
}: {
  summary: ScheduledSummary | null;
  onNavigate?: () => void;
}) {
  const t = useT("landing");
  const linkClass =
    "inline-flex min-h-8 items-center rounded-[var(--radius-sm)] px-2 text-[13px] font-medium text-[var(--color-accent)] hover:bg-[var(--color-surface-2)]";
  return (
    <div className="flex w-full items-center justify-between gap-2">
      <Link href={SCHEDULED_HREF} onClick={onNavigate} data-action="scheduled-projects"
        data-appmcp-hint="Opens Projects filtered to the scheduled ones, with the standalone jobs below" className={linkClass}>
        {t("scheduled.footerProjects")}
      </Link>
      {summary && summary.cron_jobs > 0 ? (
        <Link href={SCHEDULED_JOBS_HREF} onClick={onNavigate} data-action="scheduled-jobs"
          data-appmcp-hint="Opens the list of scheduled jobs that are not in a project" className={linkClass}>
          {t("scheduled.footerJobs")}
        </Link>
      ) : null}
    </div>
  );
}
