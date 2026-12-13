"use client";

import { useEffect, useRef } from "react";

import { Sheet } from "@/components/ui/Sheet";
import { ClockIcon, XIcon } from "@/components/ui/icons";
import { fmtElapsed } from "@/components/ui/useActivityRunning";
import { useT, type Translator } from "@/i18n";
import type { ScheduledSummary } from "@/types";

import { ScheduledPanelBody, ScheduledPanelFooter } from "./ScheduledPanel";
import { usePopover } from "./usePopover";

export { SCHEDULED_HREF } from "./scheduledItems";

function part(t: Translator, key: string, count: number): string {
  return count === 1 ? t(`scheduled.${key}One`) : t(`scheduled.${key}Many`, { count });
}

/** "3 projects · 2 cards · 1 job · next in 2h 00m"; zero parts are left out. */
export function scheduledTooltip(summary: ScheduledSummary, now: number, t: Translator): string {
  const parts = [
    summary.projects ? part(t, "projects", summary.projects) : null,
    summary.cards ? part(t, "cards", summary.cards) : null,
    summary.cron_jobs ? part(t, "jobs", summary.cron_jobs) : null,
  ].filter((p): p is string => Boolean(p));
  if (parts.length === 0) return t("scheduled.none");
  const nextMs = summary.next_run_at !== null ? summary.next_run_at * 1000 - now : null;
  if (nextMs !== null && nextMs > 0) parts.push(t("scheduled.nextIn", { time: fmtElapsed(nextMs) }));
  return parts.join(" · ");
}

/**
 * "◷ Scheduled N": everything set to start later (project schedules, parked
 * cards, standalone jobs). It opens the list of them — a dropdown under the
 * button on desktop, a bottom sheet on phones (`compact`, "◷ N") — whose
 * footer leads to Projects › Scheduled.
 */
export function ScheduledButton({
  summary,
  now,
  compact = false,
  loaded = true,
  stale = false,
  className = "",
}: {
  summary: ScheduledSummary;
  now: number;
  compact?: boolean;
  /** The activity read has succeeded at least once. */
  loaded?: boolean;
  /** The latest read failed; the list is the last good one. */
  stale?: boolean;
  className?: string;
}) {
  const t = useT("landing");
  const { open, setOpen, ref } = usePopover();
  const triggerRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const wasOpen = useRef(false);
  const total = Math.max(0, summary.total ?? 0);
  const tooltip = scheduledTooltip(summary, now, t);
  const close = () => setOpen(false);

  // The dropdown takes focus when it opens and hands it back when it closes.
  // (The phone sheet does both itself.)
  useEffect(() => {
    if (compact) return;
    if (open) panelRef.current?.focus();
    else if (wasOpen.current) triggerRef.current?.focus();
    wasOpen.current = open;
  }, [open, compact]);

  const body = (
    <ScheduledPanelBody
      summary={summary}
      now={now}
      loaded={loaded}
      stale={stale}
      onNavigate={close}
      countsLine={tooltip}
    />
  );
  const footer = <ScheduledPanelFooter summary={summary} onNavigate={close} />;
  const panelId = compact ? "scheduled-sheet" : "scheduled-panel";

  return (
    <div ref={ref} className="relative shrink-0">
      <button
        ref={triggerRef}
        type="button"
        data-component="ScheduledButton"
        data-variant={compact ? "compact" : "full"}
        title={tooltip}
        aria-label={t("scheduled.aria", { count: total })}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        onClick={() => setOpen((v) => !v)}
        className={
          compact
            ? `inline-flex h-8 shrink-0 items-center justify-center gap-1 rounded-[var(--radius-full)] border border-[var(--color-border)] bg-[var(--color-surface)] px-2 text-xs font-medium text-[var(--color-fg)] hover:bg-[var(--color-surface-2)] ${className}`
            : `inline-flex h-8 shrink-0 items-center gap-1.5 rounded-[var(--radius-full)] border border-[var(--color-border)] bg-[var(--color-surface)] px-3 text-[13px] font-medium text-[var(--color-fg)] hover:bg-[var(--color-surface-2)] ${className}`
        }
      >
        <ClockIcon size={compact ? 14 : 16} className="text-[var(--color-muted)]" />
        {compact ? null : <span aria-hidden="true">{t("scheduled.button")}</span>}
        <span aria-hidden="true" data-testid="scheduled-count" className="font-semibold tabular-nums">
          {total}
        </span>
      </button>
      {open && compact ? (
        <Sheet title={t("scheduled.panelTitle")} onClose={close} footer={footer} component="ScheduledSheet">
          <div id={panelId} aria-label={t("scheduled.panelLabel")}>
            {body}
          </div>
        </Sheet>
      ) : null}
      {open && !compact ? (
        <div
          id={panelId}
          ref={panelRef}
          role="dialog"
          aria-label={t("scheduled.panelLabel")}
          tabIndex={-1}
          data-component="ScheduledPanel"
          className="absolute left-0 top-full z-[65] mt-2 flex max-h-[min(32rem,calc(100vh-5rem))] w-[26rem] max-w-[calc(100vw-2rem)] flex-col rounded-[var(--radius-lg)] border border-[var(--color-border)] bg-[var(--color-bg)] text-sm shadow-xl outline-none"
        >
          <div className="flex items-center gap-2 border-b border-[var(--color-border)] px-3 py-2">
            <h2 className="min-w-0 flex-1 truncate text-sm font-semibold">
              {t("scheduled.panelTitle")} <span className="tabular-nums text-[var(--color-muted)]">{total}</span>
            </h2>
            <button
              type="button"
              aria-label={t("scheduled.close")}
              title={t("scheduled.close")}
              onClick={close}
              className="inline-flex h-7 w-7 items-center justify-center rounded-full text-[var(--color-muted)] hover:bg-[var(--color-surface-2)]"
            >
              <XIcon size={14} />
            </button>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto p-1.5">{body}</div>
          <div className="border-t border-[var(--color-border)] px-1.5 py-1.5">{footer}</div>
        </div>
      ) : null}
    </div>
  );
}
