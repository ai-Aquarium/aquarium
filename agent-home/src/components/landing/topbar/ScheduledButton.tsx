"use client";

import { useEffect, useRef } from "react";

import { Pill } from "@/components/ui/Pill";
import { Sheet } from "@/components/ui/Sheet";
import { ChevronUpIcon, ClockIcon, XIcon } from "@/components/ui/icons";
import { fmtElapsed } from "@/components/ui/useActivityRunning";
import { useT, type Translator } from "@/i18n";
import type { ScheduledSummary } from "@/types";

import { isPausedScheduled, sortScheduled } from "./scheduledItems";
import { ScheduledPanelBody, ScheduledPanelFooter } from "./ScheduledPanel";
import { CountBadge } from "./ScheduledRow";
import { usePopover } from "./usePopover";

export { SCHEDULED_HREF } from "./scheduledItems";

function part(t: Translator, key: string, count: number): string {
  return count === 1 ? t(`scheduled.${key}One`) : t(`scheduled.${key}Many`, { count });
}

/**
 * Tooltip for the Scheduled button:
 * - Active only: "3 projects · 2 cards · 1 job · next in 2h 00m"
 * - With paused items: "9 scheduled · 1 paused · Next: Inbox triage in 3m"
 */
export function scheduledTooltip(summary: ScheduledSummary, now: number, t: Translator): string {
  const paused = Math.max(0, summary.paused ?? 0);
  if (paused > 0) {
    const parts = [
      summary.total > 0 ? t("scheduled.scheduledCount", { count: summary.total }) : null,
      part(t, "paused", paused),
    ].filter((p): p is string => Boolean(p));
    const activeItems = summary.items
      ? sortScheduled(summary.items.filter((item) => !isPausedScheduled(item)))
      : [];
    const soonest = activeItems.find((item) => item.next_run_at !== null && item.next_run_at * 1000 > now);
    if (soonest && soonest.next_run_at !== null) {
      parts.push(
        t("scheduled.nextNamedIn", {
          name: soonest.name,
          time: fmtElapsed(soonest.next_run_at * 1000 - now),
        }),
      );
    } else {
      const nextMs = summary.next_run_at !== null ? summary.next_run_at * 1000 - now : null;
      if (nextMs !== null && nextMs > 0) parts.push(t("scheduled.nextIn", { time: fmtElapsed(nextMs) }));
    }
    return parts.join(" · ");
  }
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
  onRetry,
  className = "",
}: {
  summary: ScheduledSummary;
  now: number;
  compact?: boolean;
  /** The activity read has succeeded at least once. */
  loaded?: boolean;
  /** The latest read failed; the list is the last good one. */
  stale?: boolean;
  /** Read again after a failed read. */
  onRetry?: () => void;
  className?: string;
}) {
  const t = useT("landing");
  const { open, setOpen, ref } = usePopover();
  const triggerRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const wasOpen = useRef(false);
  const total = Math.max(0, summary.total ?? 0);
  const paused = Math.max(0, summary.paused ?? 0);
  const tooltip = scheduledTooltip(summary, now, t);
  const ariaLabel =
    paused > 0
      ? t("scheduled.ariaWithPaused", { count: total, paused })
      : t("scheduled.aria", { count: total });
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
      compact={compact}
      loaded={loaded}
      stale={stale}
      onNavigate={close}
      onRetry={onRetry}
      countsLine={tooltip}
    />
  );
  const footer = <ScheduledPanelFooter onNavigate={close} />;
  const panelId = compact ? "scheduled-sheet" : "scheduled-panel";
  const countBadge = <CountBadge>{loaded || summary.total ? total : "…"}</CountBadge>;
  const pausedPill =
    paused > 0 ? (
      <Pill small tone="warning">
        {t("scheduled.pausedShort", { count: paused })}
      </Pill>
    ) : null;
  const ring = open
    ? "border-[var(--color-accent)]"
    : paused > 0 && total === 0
      ? "border-[var(--color-warn-text)]/50"
      : "border-[var(--color-border)]";

  return (
    <div ref={ref} className="relative shrink-0">
      <button
        ref={triggerRef}
        type="button"
        data-component="ScheduledButton"
        data-variant={compact ? "compact" : "full"}
        data-paused={paused > 0 ? paused : undefined}
        title={tooltip}
        aria-label={ariaLabel}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        onClick={() => setOpen((v) => !v)}
        className={
          compact
            ? `inline-flex h-8 shrink-0 items-center justify-center gap-1 rounded-[var(--radius-full)] border ${ring} bg-[var(--color-surface)] px-2 text-xs font-medium text-[var(--color-fg)] hover:bg-[var(--color-surface-2)] ${className}`
            : `inline-flex h-8 shrink-0 items-center gap-1.5 rounded-[var(--radius-full)] border ${ring} bg-[var(--color-surface)] px-3 text-[13px] font-medium text-[var(--color-fg)] hover:bg-[var(--color-surface-2)] ${className}`
        }
      >
        <ClockIcon
          size={compact ? 14 : 16}
          className={paused > 0 && total === 0 ? "text-[var(--color-warn-text)]" : "text-[var(--color-muted)]"}
        />
        {compact ? null : <span aria-hidden="true">{t("scheduled.button")}</span>}
        <span aria-hidden="true" data-testid="scheduled-count" className="font-semibold tabular-nums">
          {total}
        </span>
        {paused > 0 && !compact ? (
          <span
            aria-hidden="true"
            data-testid="scheduled-paused-badge"
            className="inline-flex items-center rounded-full bg-[var(--color-attention-bg)] px-1.5 text-[11px] font-semibold tabular-nums text-[var(--color-warn-text)]"
          >
            {t("scheduled.pausedShort", { count: paused })}
          </span>
        ) : null}
        {paused > 0 && compact ? (
          <span
            aria-hidden="true"
            data-testid="scheduled-paused-dot"
            className="h-1.5 w-1.5 rounded-full bg-[var(--color-warn-text)]"
          />
        ) : null}
        {open && !compact ? <ChevronUpIcon size={12} className="text-[var(--color-muted)]" /> : null}
      </button>
      {open && compact ? (
        <Sheet
          title={
            <span className="inline-flex items-center gap-2">
              {t("scheduled.panelTitle")} {countBadge} {pausedPill}
            </span>
          }
          label={t("scheduled.panelLabel")}
          onClose={close}
          footer={footer}
          component="ScheduledSheet"
        >
          <div id={panelId} className="-mx-4 -my-3">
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
          className="absolute left-1/2 top-full z-[65] mt-2 flex max-h-[min(34rem,calc(100vh-5rem))] w-[27.5rem] -translate-x-1/2 max-w-[calc(100vw-2rem)] flex-col rounded-[var(--radius-lg)] border border-[var(--color-border)] bg-[var(--color-bg)] text-sm shadow-xl outline-none overflow-hidden"
        >
          <div className="flex items-center gap-2 border-b border-[var(--color-border)] px-3 py-2.5">
            <h2 className="flex min-w-0 flex-1 items-center gap-2 truncate text-sm font-semibold">
              {t("scheduled.panelTitle")} {countBadge} {pausedPill}
              <span className="truncate text-xs font-normal text-[var(--color-muted)]">· {t("scheduled.soonestFirst")}</span>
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
          <div className="min-h-0 flex-1 overflow-y-auto">{body}</div>
          <div className="border-t border-[var(--color-border)] bg-[var(--color-surface)] px-1.5 py-1.5">{footer}</div>
        </div>
      ) : null}
    </div>
  );
}
